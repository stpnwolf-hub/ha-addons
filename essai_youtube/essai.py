"""Mesure, sur cette machine, le lancement de titres YouTube sans et avec le calcul gardé."""
import sys, time
import yt_dlp
AVEC = sys.argv[1] == "avec"
class L:
    def debug(self, m):
        if m.startswith("[youtube]") and ("ownloading" in m or "olving" in m or "Calcul" in m): print(f"   {time.time()-self.t:5.2f}  {m[:110]}", flush=True)
    info = debug
    def warning(self, m): print("   !", m[:160], flush=True)
    error = warning
l = L()
for v in sys.argv[2:]:
    l.t = time.time()
    o = {"logger": l, "simulate": True, "extractor_args": {"youtube": {"skip": ["translated_subs", "dash"], "player_client": ["web_music"], "player_skip": ["webpage", "initial_data"], "fetch_pot": ["never"], "formats": ["missing_pot"]}}}
    r = "ok"
    try:
        with yt_dlp.YoutubeDL(o) as y: i = y.extract_info(f"https://music.youtube.com/watch?v={v}", download=False, process=False); r = f"{len(i['formats'])} formats"
    except Exception as e: r = str(e)[:90]
    print(("AVEC" if AVEC else "SANS"), v, f"{time.time()-l.t:.2f} s", r, flush=True)
