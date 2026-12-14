ARG BUILD_FROM=ghcr.io/home-assistant/base:3.24-2026.11.1
FROM $BUILD_FROM

RUN apk add --no-cache git openssh-client jq curl yq-go

COPY run.sh /run.sh
COPY gitignore.default /gitignore.default
RUN chmod a+x /run.sh

CMD [ "/run.sh" ]
