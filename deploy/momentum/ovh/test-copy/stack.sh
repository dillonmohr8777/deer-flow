#!/usr/bin/env bash
# Start or stop the test copy. Same contract as the production stack.sh: it runs the build named in .release.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
export TEST_ROOT=$PWD COMPOSE_PROJECT_NAME=momobot-test
# Refuse to run against any engine but the test copy's own.
[[ $TEST_ROOT == /opt/momobot-test && ${DOCKER_HOST:-} == "unix://$TEST_ROOT/engine-run/docker.sock" ]]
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
  ask_to_stop momobot-test-gateway
  # This engine holds nothing but the test copy, so whatever is left is ours: its parts and its chat containers.
  mapfile -t left < <(docker ps -aq)
  if (( ${#left[@]} )); then
    docker stop -t 5 "${left[@]}" >/dev/null 2>&1 || true
    docker container remove "${left[@]}" >/dev/null 2>&1 || true
  fi
  if docker network inspect momobot-test_deer-flow >/dev/null 2>&1; then docker network remove momobot-test_deer-flow >/dev/null; fi
  exit
fi
[[ ${1:-} == up ]]
python3 -I ops/make_config.py "$TEST_ROOT"
chmod 644 config.yaml extensions_config.json
tag=$(cut -c1-8 .release)-amd64
export MOMENTUM_GATEWAY_IMAGE=momo-gateway:$tag MOMENTUM_FRONTEND_IMAGE=momo-frontend:$tag
export DEER_FLOW_DOCKER_SOCKET=$TEST_ROOT/engine-run/docker.sock
export DEER_FLOW_CONFIG_PATH=$TEST_ROOT/config.yaml DEER_FLOW_EXTENSIONS_CONFIG_PATH=$TEST_ROOT/extensions_config.json DEER_FLOW_HOME=$TEST_ROOT/deer-flow-home
docker compose --env-file test.env -p momobot-test -f src/docker/docker-compose.yaml -f src/docker/docker-compose.dood.yaml -f ops/compose.yaml \
  up -d --no-build --pull never redis ai gateway frontend nginx >run/compose.log 2>&1 || { echo "Compose start failed, see $TEST_ROOT/run/compose.log"; exit 1; }
