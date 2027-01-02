#!/bin/sh
# Before anything else runs here: nothing leads from this container to Opsis, its database or
# the computer it runs on (ADR-046). Docker's own networks would let a script reach any port
# that a container publishes, and on a laptop the laptop itself. So traffic to them goes
# nowhere, and then this gives up the right to change routes, for good.
set -eu

gateway=$(ip -4 route show default | sed -n 's/^default via \([0-9.]*\).*/\1/p' | head -n 1)
# Docker's networks, Docker Desktop's way to the computer, and link-local addresses (a cloud
# server's metadata). SCRIPT_BLOCKED_NETWORKS adds to them.
blocked="172.16.0.0/12 192.168.65.0/24 169.254.0.0/16 ${SCRIPT_BLOCKED_NETWORKS:-}"
if [ -n "$gateway" ]; then
  ip -4 route add blackhole "$gateway/32"
fi
for network in $(echo "$blocked" | tr ',' ' '); do
  ip -4 route add blackhole "$network"
done
# A network of yours that lies within one of those, and that scripts may reach.
for network in $(echo "${SCRIPT_ALLOWED_NETWORKS:-}" | tr ',' ' '); do
  ip -4 route add "$network" via "$gateway"
done
# Docker gives this network no IPv6. Should it ever: none of it.
ip -6 route add blackhole ::/0 metric 1 2>/dev/null || true

# From here on: root without rights, except to become another user (server.py).
exec setpriv --inh-caps=-all --bounding-set=-all,+setuid,+setgid --no-new-privs \
  python -I -B -u /app/server.py
