#!/usr/bin/with-contenv bashio
# shellcheck shell=bash
# Git Sync : synchronise le dossier de configuration de Home Assistant avec GitHub.
#  1. sauvegarde les modifications faites dans l'UI (commit local)
#  2. récupère les changements de GitHub (rebase)
#  3. pousse le tout vers GitHub
#  4. si des changements sont arrivés de GitHub : vérifie la config, puis recharge ou redémarre
#     (rien n'est rechargé quand seuls des fichiers d'affichage ont changé)
#  5. applique apps.yaml : dépôts de la boutique, apps installées, réglages, démarrage



REPOSITORY=$(bashio::config 'repository')
BRANCH=$(bashio::config 'branch')
AFTER_PULL=$(bashio::config 'after_pull')
CONFIG_DIR=/homeassistant
KEY=/data/id_ed25519
KNOWN_HOSTS=/data/known_hosts

PUBKEY=""
COMMIT=""

# ---------- statut publié dans Home Assistant (sensor.git_sync) ----------
publish() {
    local state="$1" message="$2" extra="${3:-}"
    local payload
    payload=$(jq -n \
        --arg state "$state" \
        --arg message "$message" \
        --arg commit "$COMMIT" \
        --arg key "$PUBKEY" \
        --arg extra "$extra" \
        --arg time "$(date -Iseconds)" \
        '{state: $state, attributes: {friendly_name: "Git Sync", icon: "mdi:source-branch", message: $message, commit: $commit, public_key: $key, detail: $extra, last_run: $time}}')
    curl -sS -o /dev/null -X POST \
        -H "Authorization: Bearer ${SUPERVISOR_TOKEN}" \
        -H "Content-Type: application/json" \
        -d "$payload" \
        "http://supervisor/core/api/states/sensor.git_sync" || true
}

fail() {
    bashio::log.error "$1"
    publish "error" "$1" "${2:-}"
    exit 1
}

# ---------- que recharger après une mise en ligne ----------
# Recharger tout le YAML (homeassistant.reload_all) relance toutes les automatisations :
# leurs attentes en cours (« depuis 3 min ») et les scripts qui tournent sont perdus.
# Quand seuls des fichiers d'affichage ont changé, c'est inutile :
#  - dashboards/ : un tableau de bord YAML est relu tout seul au prochain chargement de la page ;
#  - www/, tests/, .github/, *.md, .gitignore : rien à relire côté Home Assistant ;
#  - themes/ : il suffit de recharger les thèmes.
# Tout autre fichier (packages, automations, configuration.yaml, custom_templates…) : tout recharger.
# Affiche : tout | themes | rien
reload_scope() {
    local f scope=rien
    for f in $1; do
        case "$f" in
            dashboards/*|www/*|tests/*|.github/*|*.md|.gitignore) ;;
            themes/*) scope=themes ;;
            *) echo tout; return 0 ;;
        esac
    done
    echo "$scope"
}

call_service() { # call_service DOMAINE SERVICE : appelle une action de Home Assistant
    curl -sS -o /dev/null -X POST \
        -H "Authorization: Bearer ${SUPERVISOR_TOKEN}" \
        "http://supervisor/core/api/services/${1}/${2}" || true
}

# ---------- apps (anciennement add-ons) déclarées dans apps.yaml ----------
# apps.yaml (dans la config, versionné) décrit les dépôts de la boutique et les apps
# voulues : Git Sync ajoute les dépôts, installe, règle et démarre les apps.
# Les valeurs sensibles s'écrivent `!secret nom` et viennent de secrets.yaml (jamais sur GitHub).
APPS_FILE="${CONFIG_DIR}/apps.yaml"
SECRETS_FILE="${CONFIG_DIR}/secrets.yaml"
APPS_SUMMARY=""

sv() { # sv MÉTHODE CHEMIN [JSON] : appel à l'API du Supervisor, renvoie le JSON
    local method="$1" path="$2" body="${3:-}"
    if [ -n "$body" ]; then
        curl -sS -X "$method" -H "Authorization: Bearer ${SUPERVISOR_TOKEN}" \
            -H "Content-Type: application/json" -d "$body" "http://supervisor${path}"
    else
        curl -sS -X "$method" -H "Authorization: Bearer ${SUPERVISOR_TOKEN}" "http://supervisor${path}"
    fi
}

sv_ok() { # sv_ok MÉTHODE CHEMIN [JSON] : échoue si le Supervisor répond une erreur
    local out
    out=$(sv "$@") || { echo "$out"; return 1; }
    [ "$(echo "$out" | jq -r '.result // "error"')" = "ok" ] || { echo "$out" | jq -r '.message // .'; return 1; }
    echo "$out"
}

apps_note() { APPS_SUMMARY="${APPS_SUMMARY}${1}; "; bashio::log.info "Apps : $1"; }

apply_apps() {
    [ -f "$APPS_FILE" ] || return 0
    local json missing name url known slug key info state want_state cur des merged out extra

    # Vérifie que chaque `!secret` existe dans secrets.yaml (sans jamais afficher les valeurs)
    missing=""
    for name in $(yq -r '[.. | select(tag == "!secret")] | .[]' "$APPS_FILE"); do
        if [ ! -f "$SECRETS_FILE" ] || [ "$(yq -r "has(\"${name}\")" "$SECRETS_FILE")" != "true" ]; then
            missing="${missing}${name} "
        fi
    done
    [ -z "$missing" ] || { APPS_ERROR="Secrets manquants dans secrets.yaml : ${missing}"; return 1; }

    if [ -f "$SECRETS_FILE" ]; then
        json=$(SECRETS="$SECRETS_FILE" yq -o=json \
            'load(env(SECRETS)) as $s | (.. | select(tag == "!secret")) |= (. as $k | $s | .[$k])' "$APPS_FILE") \
            || { APPS_ERROR="apps.yaml illisible"; return 1; }
    else
        json=$(yq -o=json '.' "$APPS_FILE") || { APPS_ERROR="apps.yaml illisible"; return 1; }
    fi

    # 1. dépôts de la boutique
    known=$(sv GET /store/repositories | jq -r '.data[]?.source' | tr 'A-Z' 'a-z' | sed 's|\.git$||; s|/$||')
    for url in $(echo "$json" | jq -r '.repositories[]? // empty'); do
        if ! echo "$known" | grep -qxF "$(echo "$url" | tr 'A-Z' 'a-z' | sed 's|\.git$||; s|/$||')"; then
            out=$(sv_ok POST /store/repositories "$(jq -n --arg r "$url" '{repository: $r}')") \
                || { APPS_ERROR="Ajout du dépôt ${url} refusé : ${out}"; return 1; }
            apps_note "dépôt ajouté ${url}"
        fi
    done

    # 2. chaque app : installer, régler, démarrer
    for key in $(echo "$json" | jq -r '.apps // {} | keys[]'); do
        # La clé peut être le slug complet (cf6b56a3_linky) ou court (linky)
        slug=$(sv GET /store | jq -r --arg k "$key" \
            '[.data.addons[]?.slug | select(. == $k or endswith("_" + $k))] | if length == 1 then .[0] else (map(select(. == $k)) | .[0] // "") end')
        [ -n "$slug" ] || { APPS_ERROR="App « ${key} » introuvable (ou ambiguë) dans la boutique"; return 1; }

        info=$(sv GET "/addons/${slug}/info" | jq '.data // {}')
        if [ "$(echo "$info" | jq -r '.version // empty')" = "" ]; then
            apps_note "installation de ${slug}"
            out=$(sv_ok POST "/store/addons/${slug}/install") \
                || { APPS_ERROR="Installation de ${slug} refusée : ${out}"; return 1; }
            info=$(sv GET "/addons/${slug}/info" | jq '.data // {}')
        fi

        # Réglages : on fusionne ce qui est déclaré par-dessus les réglages actuels
        cur=$(echo "$info" | jq '.options // {}')
        des=$(echo "$json" | jq --arg k "$key" '.apps[$k].options // {}')
        # Fusion profonde ; les listes sont fusionnées élément par élément (même position),
        # pour pouvoir changer un réglage dans une liste sans tout réécrire (ni les secrets).
        merged=$(jq -n --argjson c "$cur" --argjson d "$des" '
            def dm(a; b):
              if (a|type) == "object" and (b|type) == "object" then
                reduce (b|keys_unsorted[]) as $k (a; .[$k] = dm(a[$k]; b[$k]))
              elif (a|type) == "array" and (b|type) == "array" and (b|length) > 0 then
                [range(0; ([a|length, b|length]|max)) as $i |
                  if $i < (b|length) then dm(a[$i]; b[$i]) else a[$i] end]
              else b end;
            dm($c; $d)')
        CHANGED_OPTIONS=false
        if [ "$(jq -n --argjson c "$cur" --argjson m "$merged" '$c == $m')" != "true" ]; then
            out=$(sv_ok POST "/addons/${slug}/options" "$(jq -n --argjson o "$merged" '{options: $o}')") \
                || { APPS_ERROR="Réglages de ${slug} refusés : ${out}"; return 1; }
            CHANGED_OPTIONS=true
            apps_note "réglages de ${slug} mis à jour"
        fi

        # Démarrage auto, chien de garde, mise à jour auto (facultatifs)
        extra=$(echo "$json" | jq --arg k "$key" '.apps[$k] | {boot, watchdog, auto_update} | with_entries(select(.value != null))')
        if [ "$extra" != "{}" ]; then
            if [ "$(echo "$info" | jq --argjson e "$extra" '. as $i | $e | to_entries | all(.value == $i[.key])')" != "true" ]; then
                out=$(sv_ok POST "/addons/${slug}/options" "$extra") \
                    || { APPS_ERROR="Paramètres de ${slug} refusés : ${out}"; return 1; }
                apps_note "paramètres de ${slug} mis à jour"
            fi
        fi

        # État voulu : started (défaut) ou stopped
        want_state=$(echo "$json" | jq -r --arg k "$key" '.apps[$k].state // "started"')
        state=$(sv GET "/addons/${slug}/info" | jq -r '.data.state // "unknown"')
        if [ "$want_state" = "started" ]; then
            if [ "$state" != "started" ]; then
                out=$(sv_ok POST "/addons/${slug}/start") \
                    || { APPS_ERROR="Démarrage de ${slug} impossible : ${out}"; return 1; }
                apps_note "${slug} démarrée"
            elif [ "$CHANGED_OPTIONS" = true ]; then
                out=$(sv_ok POST "/addons/${slug}/restart") \
                    || { APPS_ERROR="Redémarrage de ${slug} impossible : ${out}"; return 1; }
                apps_note "${slug} redémarrée"
            fi
        elif [ "$want_state" = "stopped" ] && [ "$state" = "started" ]; then
            sv_ok POST "/addons/${slug}/stop" >/dev/null || true
            apps_note "${slug} arrêtée"
        fi
    done
    return 0
}

# Applique apps.yaml puis publie le statut final
finish() {
    local state="$1" message="$2" extra="${3:-}"
    APPS_ERROR=""
    if ! apply_apps; then
        bashio::log.error "Apps : ${APPS_ERROR}"
        publish "error" "Config OK, mais apps.yaml : ${APPS_ERROR}" "$extra"
        exit 1
    fi
    [ -n "$APPS_SUMMARY" ] && message="${message}. Apps : ${APPS_SUMMARY}"
    publish "$state" "$message" "$extra"
}

# ---------- clé SSH (générée une seule fois, reste dans l'add-on) ----------
if [ ! -f "$KEY" ]; then
    bashio::log.info "Génération de la clé de déploiement"
    ssh-keygen -t ed25519 -N "" -C "home-assistant-git-sync" -f "$KEY" -q
fi
chmod 600 "$KEY"
PUBKEY=$(cat "${KEY}.pub")
echo "github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl" > "$KNOWN_HOSTS"
export GIT_SSH_COMMAND="ssh -i ${KEY} -o IdentitiesOnly=yes -o BatchMode=yes -o HostKeyAlgorithms=ssh-ed25519 -o StrictHostKeyChecking=yes -o UserKnownHostsFile=${KNOWN_HOSTS}"
bashio::log.info "Clé publique de déploiement : ${PUBKEY}"

git config --global --add safe.directory "$CONFIG_DIR"
git config --global user.name "Home Assistant"
git config --global user.email "home-assistant@git-sync.local"
git config --global init.defaultBranch "$BRANCH"
git config --global pull.rebase true

cd "$CONFIG_DIR" || fail "Dossier ${CONFIG_DIR} introuvable"

# ---------- accès au dépôt ----------
if ! REMOTE_HEADS=$(git ls-remote --heads "$REPOSITORY" 2>&1); then
    if echo "$REMOTE_HEADS" | grep -qiE "permission denied|could not read from remote|not found"; then
        bashio::log.warning "GitHub refuse l'accès : ajoute la clé publique ci-dessus comme Deploy key (avec Allow write access) au dépôt."
        publish "waiting_deploy_key" "Ajouter la clé publique comme Deploy key (write) sur GitHub" "$REMOTE_HEADS"
        exit 1
    fi
    fail "Impossible de joindre le dépôt" "$REMOTE_HEADS"
fi
REMOTE_HAS_BRANCH=false
echo "$REMOTE_HEADS" | grep -q "refs/heads/${BRANCH}$" && REMOTE_HAS_BRANCH=true

# ---------- .gitignore : toujours garantir l'exclusion des secrets ----------
ensure_gitignore() {
    if [ ! -f .gitignore ]; then
        cp /gitignore.default .gitignore
    else
        # Ajoute les règles par défaut qui manquent (sans toucher aux règles existantes)
        local line missing=""
        while IFS= read -r line; do
            case "$line" in ""|"#"*) continue ;; esac
            grep -qxF -- "$line" .gitignore || missing="${missing}${line}"$'\n'
        done < /gitignore.default
        if [ -n "$missing" ]; then
            printf '\n# Ajouté par Git Sync\n%s' "$missing" >> .gitignore
        fi
    fi
    # Arrête de suivre les fichiers désormais ignorés (ils restent sur le disque)
    git ls-files -ci --exclude-standard -z | xargs -0 -r git rm -q --cached --
}

# Garde-fou : refuse de committer quoi que ce soit qui ressemble à un secret
check_no_secrets() {
    local bad
    bad=$(git diff --cached --name-only | grep -E '(^|/)secrets\.yaml$|^\.storage/(auth|auth_provider|onboarding|core\.config_entries|cloud|http)|\.db(-wal|-shm)?$|(^|/)\.ssh/|\.pem$|\.key$' || true)
    if [ -n "$bad" ]; then
        git reset -q
        fail "Fichiers sensibles détectés, rien n'a été committé" "$bad"
    fi
}

# Exclut les gros fichiers (limite GitHub)
exclude_big_files() {
    mkdir -p .git/info
    find . -path ./.git -prune -o -type f -size +20480k -print 2>/dev/null | sed 's|^\./|/|' >> .git/info/exclude || true
}

# ---------- première initialisation ----------
if [ ! -d .git ]; then
    bashio::log.info "Initialisation du dépôt Git dans ${CONFIG_DIR}"
    git init -q -b "$BRANCH"
fi
git remote get-url origin >/dev/null 2>&1 || git remote add origin "$REPOSITORY"
if ! git rev-parse -q --verify HEAD >/dev/null 2>&1; then
    bashio::log.info "Premier commit de la configuration"
    ensure_gitignore
    exclude_big_files
    if [ "$REMOTE_HAS_BRANCH" = true ]; then
        # Le dépôt distant contient déjà quelque chose : on part de son historique
        # sans toucher aux fichiers locaux, qui deviennent un commit par-dessus.
        git fetch -q origin "$BRANCH" || fail "git fetch a échoué"
        git reset -q "origin/${BRANCH}"
    fi
    git add -A
    check_no_secrets
    git commit -q -m "Import initial de la configuration Home Assistant" || true
fi

CURRENT_REMOTE=$(git remote get-url origin 2>/dev/null || echo "")
[ "$CURRENT_REMOTE" = "$REPOSITORY" ] || fail "Le remote origin (${CURRENT_REMOTE}) ne correspond pas à ${REPOSITORY}"

# Si un rebase précédent est resté en plan, on l'annule
if [ -d .git/rebase-merge ] || [ -d .git/rebase-apply ]; then
    git rebase --abort || true
fi

# ---------- 1. modifications locales (UI) ----------
ensure_gitignore
git add -A
if ! git diff --cached --quiet; then
    check_no_secrets
    CHANGED=$(git diff --cached --name-only | head -20 | tr '\n' ' ')
    git commit -q -m "Modifications faites dans Home Assistant (${CHANGED})"
    bashio::log.info "Modifications locales sauvegardées : ${CHANGED}"
fi

# ---------- 2. changements venant de GitHub ----------
PULLED_FILES=""
if [ "$REMOTE_HAS_BRANCH" = true ]; then
    BEFORE=$(git rev-parse HEAD)
    git fetch -q origin "$BRANCH" || fail "git fetch a échoué"
    PULLED_FILES=$(git diff --name-only HEAD..."origin/${BRANCH}" -- 2>/dev/null | sort -u | tr '\n' ' ')
    if [ -n "$(git rev-list HEAD.."origin/${BRANCH}")" ]; then
        if ! OUT=$(git rebase "origin/${BRANCH}" 2>&1); then
            git rebase --abort || true
            CONFLICT_BRANCH="ha-conflit-$(date +%Y%m%d-%H%M%S)"
            git push -q origin "HEAD:refs/heads/${CONFLICT_BRANCH}" || true
            fail "Conflit entre les modifs locales et GitHub. Modifs locales poussées sur la branche ${CONFLICT_BRANCH}, rien n'a été appliqué." "$OUT"
        fi
        bashio::log.info "Changements récupérés depuis GitHub : ${PULLED_FILES}"
    fi
    AFTER=$(git rev-parse HEAD)
    [ "$BEFORE" = "$AFTER" ] && PULLED_FILES=""
fi

# ---------- 3. push ----------
if [ "$REMOTE_HAS_BRANCH" = false ] || [ -n "$(git rev-list "origin/${BRANCH}"..HEAD 2>/dev/null)" ]; then
    if ! OUT=$(git push -q origin "HEAD:refs/heads/${BRANCH}" 2>&1); then
        if echo "$OUT" | grep -qiE "permission|denied|read only|write access"; then
            publish "waiting_deploy_key" "La Deploy key doit avoir « Allow write access »" "$OUT"
            exit 1
        fi
        fail "git push a échoué" "$OUT"
    fi
    git fetch -q origin "$BRANCH" || true
    bashio::log.info "Poussé vers GitHub"
fi

COMMIT=$(git rev-parse --short HEAD)

# ---------- 4. appliquer ----------
if [ -z "$PULLED_FILES" ]; then
    bashio::log.info "Aucun changement venant de GitHub. Commit actuel : ${COMMIT}"
    finish "ok" "À jour, aucun changement venant de GitHub"
    exit 0
fi

bashio::log.info "Vérification de la configuration..."
if ! bashio::core.check; then
    # On remet les fichiers dans l'état d'avant, pour qu'un redémarrage imprévu
    # ne démarre jamais Home Assistant sur une config cassée.
    BAD=$(git rev-parse --short HEAD)
    git reset -q --hard "$BEFORE"
    COMMIT=$(git rev-parse --short HEAD)
    fail "Nouvelle config INVALIDE (commit ${BAD}) : fichiers remis à l'état précédent, rien n'a été appliqué. Corriger sur GitHub puis relancer." "$PULLED_FILES"
fi

case "$AFTER_PULL" in
    restart)
        bashio::log.info "Config valide, redémarrage de Home Assistant"
        finish "ok" "Config valide, redémarrage lancé" "$PULLED_FILES"
        bashio::core.restart
        ;;
    reload)
        case "$(reload_scope "$PULLED_FILES")" in
            rien)
                bashio::log.info "Config valide, seul l'affichage a changé : rien à recharger"
                finish "ok" "Config valide, affichage seul : rien rechargé (rafraîchir la page pour voir le tableau de bord)" "$PULLED_FILES"
                ;;
            themes)
                bashio::log.info "Config valide, seul l'affichage a changé : rechargement des thèmes"
                call_service frontend reload_themes
                finish "ok" "Config valide, affichage seul : thèmes rechargés, règles non touchées" "$PULLED_FILES"
                ;;
            *)
                bashio::log.info "Config valide, rechargement du YAML"
                call_service homeassistant reload_all
                finish "ok" "Config valide et rechargée (un redémarrage peut être nécessaire pour configuration.yaml)" "$PULLED_FILES"
                ;;
        esac
        ;;
    *)
        finish "ok" "Config valide, non appliquée (after_pull: none)" "$PULLED_FILES"
        ;;
esac
exit 0
