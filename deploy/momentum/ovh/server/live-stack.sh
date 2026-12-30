#!/bin/bash
set -euo pipefail
umask 077
cd /opt/momobot
D=$PWD
project=momobot-prod
# Ask the app itself to stop. Its container starts it through a shell that never passes the stop signal on, so a plain
# `docker stop` waits out its whole timer and then kills it. Asked directly, it closes its database and its chat
# containers and exits. Finds it by walking down from the container's first process, which works in any engine.
ask_to_stop() {
  local pid i
  pid=$(docker inspect "$1" --format '{{.State.Pid}}' 2>/dev/null) || return 0
  while [[ -n $pid && $pid != 0 ]] && ! tr '\0' ' ' <"/proc/$pid/cmdline" 2>/dev/null | grep -q '/bin/uvicorn '; do
    pid=$(pgrep -P "$pid" | head -1) || true
  done
  if [[ -z $pid || $pid == 0 ]]; then echo "Could not find the app inside $1, using the slow stop"; return 0; fi
  kill -TERM "$pid" 2>/dev/null || true
  for ((i = 0; i < 90; i++)); do
    if [[ $(docker inspect "$1" --format '{{.State.Running}}') != true ]]; then echo "The app closed cleanly"; return 0; fi
    sleep 0.5
  done
}
if [[ ${1:-} == down ]]; then
  ask_to_stop "$project-gateway"
  # Never re-evaluate an application env file to turn it off.
  for n in nginx frontend gateway redis; do
    if docker container inspect "$project-$n" >/dev/null 2>&1; then
      docker stop -t 90 "$project-$n" >/dev/null
      docker container remove "$project-$n" >/dev/null
    fi
  done
  if docker network inspect "$project"_deer-flow >/dev/null 2>&1; then
    docker network remove "$project"_deer-flow >/dev/null
  fi
  docker info >/dev/null
  exit
fi
[[ $1 == up && -f RESTORED && ! -e FENCED ]]
export COMPOSE_PROJECT_NAME=$project PORT=2026 BIND_HOST=127.0.0.1
arch=$(dpkg --print-architecture)
# The build named in .release, written by the release tool. This line used to name one build.
build=$(cut -c1-8 .release)
[[ $build =~ ^[0-9a-f]{8}$ ]]
export MOMENTUM_GATEWAY_IMAGE=momo-gateway:$build-$arch MOMENTUM_FRONTEND_IMAGE=momo-frontend:$build-$arch
export DEER_FLOW_EXTENSIONS_CONFIG_PATH=$D/extensions_config.json DEER_FLOW_HOME=$D/deer-flow-home
export MOMOBOT_REALIP_CONF=$D/src/deploy/momentum/pc/nginx-realip.conf
echo '4c1e4be7c3f135d8387154226ebc5088f410373ccbeab68e72b719838b443453  compose.pc.yaml' | sha256sum -c -
layers=(-f src/docker/docker-compose.yaml -f src/deploy/momentum/mac/compose.funnel.yaml)
if [[ -e LIVE ]]; then
  [[ -f PC-FENCED && -s .env && -s frontend.env && -s secrets/backup.key ]]
  cmp -s LIVE PC-FENCED
  export DEER_FLOW_CONFIG_PATH=$D/config.yaml
  envfile=.env
  layers+=(-f src/docker/docker-compose.dood.yaml -f compose.pc.yaml -f ops/live.yaml)
else
  [[ ! -e MOVING ]]
  python3 -I ops/seal.py
  export DEER_FLOW_CONFIG_PATH=$D/run/config.yaml
  envfile=run/dummy.env
  layers+=(-f run/mounts.yaml -f ops/sealed.yaml)
fi
docker compose --env-file "$envfile" -p "$project" "${layers[@]}" -f ops/images.yaml up -d --no-build --pull never redis gateway frontend nginx >/dev/null 2>&1 ||
  { echo "Compose start failed, output withheld"; exit 1; }
ops/probe.sh ready
