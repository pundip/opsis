# syntax=docker/dockerfile:1
# The renderer: headless Chromium, for dashboards as PDF and PNG files (Compose profile
# `render`, ADR-044). Chromium comes from Debian with its current security fixes, so build
# it again from time to time:
#   docker compose --profile render build --pull --no-cache renderer
FROM node:24-bookworm-slim
# Liberation has the shapes and widths of Arial. Noto has every other script, and emoji.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
         chromium-headless-shell fonts-liberation fonts-noto-core fonts-noto-cjk fonts-noto-color-emoji \
    && rm -rf /var/lib/apt/lists/* /usr/local/lib/node_modules \
    && groupadd --gid 10001 opsis \
    && groupadd --gid 10002 browser \
    && useradd --uid 10002 --gid browser --no-create-home --home-dir /tmp --shell /usr/sbin/nologin browser \
    # The socket's folder: this service writes in it, and the api's group may reach it. The
    # api's image has the same one, as the volume takes after whichever comes first.
    && install -d -o root -g opsis -m 0750 /run/renderer \
    && install -d /page
COPY fonts.conf /etc/fonts/local.conf
WORKDIR /app
COPY server.mjs server.test.mjs ./
# In the api's group, for the socket. The browser gets another user (server.mjs).
USER 0:10001
CMD ["node", "server.mjs"]
