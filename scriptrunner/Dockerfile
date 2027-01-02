# syntax=docker/dockerfile:1
# Runs the Python scripts that admins write in Opsis (Compose profile `scripts`, ADR-046).
# What scripts can import is in requirements.in. After a change there: npm run lock:scripts
FROM python:3.12-slim-bookworm
COPY requirements.txt /tmp/
RUN apt-get update \
    && apt-get install -y --no-install-recommends iproute2 \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --root-user-action=ignore --no-cache-dir --disable-pip-version-check \
         --require-hashes --only-binary :all: -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt \
    && groupadd --gid 10001 opsis \
    # A user for scripts that run as jobs, one for scripts that are tried out, and one that
    # installs extra packages. None of them is in the group above.
    && for user in 10010:job 10011:test 10012:packages; do \
         groupadd --gid "${user%%:*}" "script-${user##*:}" \
         && useradd --uid "${user%%:*}" --gid "${user%%:*}" --no-create-home --home-dir /tmp \
              --shell /usr/sbin/nologin "script-${user##*:}" || exit 1; \
       done \
    # The socket's folder: this service writes in it, and the api's group may reach it. The
    # api's image has the same one, as the volume takes after whichever comes first.
    && install -d -o root -g opsis -m 0750 /run/scripts \
    # Each user's folder. Files in the first two belong to this service's group, so that it
    # can read them, and nobody else can.
    && install -d -o root -g root -m 0711 /work \
    && install -d -o 10010 -g opsis -m 2770 /work/job \
    && install -d -o 10011 -g opsis -m 2770 /work/test \
    && install -d -o 10012 -g 10012 -m 0755 /work/packages
WORKDIR /app
COPY start.sh server.py helper.py harness.py opsis.py test_scriptrunner.py ./
# In the api's group, for the socket. Scripts get another user (server.py).
USER 0:10001
CMD ["sh", "/app/start.sh"]
