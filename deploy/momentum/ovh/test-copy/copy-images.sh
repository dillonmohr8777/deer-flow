#!/usr/bin/env bash
# First install only: copy finished images from the server's engine into the test copy's engine, one at a time and
# slowly, so production's disk never notices. It only reads from the server's engine.
#   copy-images.sh <commit of the live build>
set -euo pipefail
own=unix:///opt/momobot-test/engine-run/docker.sock
short=${1:?commit}
short=${short:0:8}
slowly() { # MiB per second
  python3 -I -c '
import sys, time
rate, start, sent = int(sys.argv[1]) << 20, time.monotonic(), 0
while chunk := sys.stdin.buffer.read(1 << 20):
    sys.stdout.buffer.write(chunk)
    sent += len(chunk)
    time.sleep(max(0, sent / rate - (time.monotonic() - start)))
' "$1"
}
copy() { # <image on the server> <name in the test engine>
  local id
  id=$(docker image inspect "$1" --format '{{.Id}}')
  if [[ $(docker -H "$own" image inspect "$2" --format '{{.Id}}' 2>/dev/null) == "$id" ]]; then echo "have $2"; return; fi
  (( $(df -Pm /opt | awk 'NR==2{print $4}') > 3 * $(docker image inspect "$1" --format '{{.Size}}') / 1048576 + 8192 )) ||
    { echo "STOP: not enough free disk to copy $2"; exit 1; }
  docker save "$1" | slowly "${COPY_RATE:-90}" | docker -H "$own" load >/dev/null
  docker -H "$own" tag "$id" "$2"
  echo "copied $2"
}
# The two images every customer chat starts from. The big one goes first, while there is most room.
for image in ghcr.io/bytedance/deer-flow-sandbox-network-proxy:latest enterprise-public-cn-beijing.cr.volces.com/vefaas-public/all-in-one-sandbox:1.11.0; do
  copy "$image" "$image"
done
copy "$(docker inspect momobot-prod-redis --format '{{.Image}}')" momobot-test-redis:pinned
copy "$(docker inspect momobot-prod-nginx --format '{{.Image}}')" momobot-test-nginx:pinned
for name in gateway frontend; do copy "momo-$name:$short-amd64" "momo-$name:$short-amd64"; done
echo "all images are in the test engine"
