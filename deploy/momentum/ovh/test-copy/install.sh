#!/usr/bin/env bash
# Create or refresh the test copy. Runs as root on the server.
#   install.sh <commit>   reads the test AI key on stdin. Safe to run again: secrets, data and old builds are kept.
# It adds one ordinary user (momotest), the packages for a second container engine, /opt/momobot-test, and systemd units
# named momobot-test. It does not touch the server's own engine.
set -euo pipefail
umask 077
KIT=$(cd "$(dirname "$0")" && pwd)
T=/opt/momobot-test
want=${1:?commit}
want=${want:0:8}
owner=${SUDO_USER:-ubuntu}
IFS= read -r ai_key
[[ ${#ai_key} -ge 32 ]]
if ! command -v newuidmap >/dev/null || ! command -v dockerd-rootless.sh >/dev/null; then
  # New packages only. If this would upgrade or remove anything on the production server, stop.
  packages=(docker-ce-rootless-extras uidmap)
  apt-get -s install --no-install-recommends "${packages[@]}" | grep -q '^0 upgraded, .* 0 to remove' ||
    { echo "STOP: installing the second engine would change other packages"; exit 1; }
  NEEDRESTART_MODE=l DEBIAN_FRONTEND=noninteractive apt-get -qq install -y --no-install-recommends --no-upgrade "${packages[@]}" >/dev/null
fi
id momotest >/dev/null 2>&1 || useradd --system --user-group --no-create-home --home-dir "$T/engine-home" --shell /usr/sbin/nologin momotest
grep -q '^momotest:' /etc/subuid || usermod --add-subuids 400000-465535 --add-subgids 400000-465535 momotest
install -d -m 711 "$T" "$T/sock"
install -d -m 711 -o "$owner" "$T/sock/ai"
install -d -m 755 -o momotest -g momotest "$T/sock/web"
install -d -m 755 "$T/ops"
install -d -m 700 "$T"/{run,backups}
install -d -m 700 -o momotest -g momotest "$T"/{engine,engine-home,engine-run,deer-flow-home}
for f in stack.sh backup.sh; do install -m 700 "$KIT/$f" "$T/ops/$f"; done
for f in engine.json compose.yaml practice_ai.py seed.py smoke.py make_config.py; do install -m 644 "$KIT/$f" "$T/ops/$f"; done
random() { head -c 32 /dev/urandom | base64 | tr -d '/+=\n'; }
if [[ ! -s $T/test.env ]]; then
  {
    echo MOMOBOT_TEST_COPY=yes
    echo "BETTER_AUTH_SECRET=$(random)"
    echo "DEER_FLOW_INTERNAL_AUTH_TOKEN=$(random)"
    echo "AUTH_JWT_SECRET=$(random)"
    echo "DEER_FLOW_AUTH_COOKIE_PREFIX=test_"
    echo "MOMOBOT_NEON_BRIDGE_TOKEN=$ai_key"
    echo GATEWAY_ENABLE_DOCS=false
    # Practice mode for every way out. There is no real key behind any of them either.
    for n in BUFFER GBP EMAIL CF_PAGES WP GOOGLE_ADS META_ADS; do echo "${n}_DRY_RUN=true"; done
  } >"$T/test.env"
fi
[[ -e $T/frontend.env ]] || echo MOMOBOT_SITE_URL=http://127.0.0.1:2036 >"$T/frontend.env"
if [[ ! -s $T/.release ]]; then
  mv -T "$T/src.$want" "$T/src"
  cp "$T/src/.momo-commit" "$T/.release"
fi
install -m 644 "$KIT/momobot-test.slice" "$KIT/momobot-test.service" "$KIT/momobot-test-engine.service" /etc/systemd/system/
systemctl daemon-reload
systemctl start momobot-test-engine.service
export DOCKER_HOST=unix://$T/engine-run/docker.sock
for ((n = 0; n < 60; n++)); do if docker info >/dev/null 2>&1; then break; fi; sleep 1; done
docker info --format '{{.SecurityOptions}}' | grep -q rootless || { echo "STOP: the second engine did not start as an ordinary user"; exit 1; }
for v in gateway redis; do docker volume create --label momobot-test=yes "momobot-test_$v-data" >/dev/null; done
echo "test copy installed for $(cut -c1-8 "$T/.release")"
