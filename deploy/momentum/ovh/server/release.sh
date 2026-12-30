#!/usr/bin/env bash
# Switch MomoBot to another build on the OVH server, with a backup first and an automatic return if a check fails.
#   release.sh <test|live> switch <commit>   the same steps for both sides, so the test copy rehearses the live one
#   release.sh <test|live> back              return to the build that ran before the last switch
#   release.sh <test|live> state
# Exit codes: 0 done, 1 refused and nothing changed, 3 the new build failed and the old one is back and healthy,
#             4 the return also failed: a person is needed now.
# Nothing here deletes an image, a backup, a source tree or a database. Run it through momo_release.py on the Mac.
set -euo pipefail
umask 077
KIT=$(cd "$(dirname "$0")" && pwd)
OPT=${MOMO_OPT:-/opt}
side=${1:-} act=${2:-} want=${3:-}
unset DOCKER_HOST
case $side in
  test) # The test copy has a container engine of its own, run by an ordinary user. Production uses the server's.
    ROOT=$OPT/momobot-test UNIT=momobot-test.service NAME=momobot-test SOAK=${MOMO_SOAK:-20} VOLUMES=$OPT/momobot-test/engine/volumes
    export DOCKER_HOST=unix://$ROOT/engine-run/docker.sock ;;
  live)
    ROOT=$OPT/momobot UNIT=momobot.service NAME=momobot-prod SOAK=${MOMO_SOAK:-60} VOLUMES=${MOMO_VOLUMES:-/var/lib/docker/volumes} ;;
  *) echo "usage: release.sh <test|live> <switch|back|state> [commit]" >&2; exit 2 ;;
esac
READY_LIMIT=${MOMO_READY_LIMIT:-240}
IDLE_LIMIT=${MOMO_IDLE_LIMIT:-600}
DB=$VOLUMES/${NAME}_gateway-data/_data/data/deerflow.db
VERSIONS=/app/backend/packages/harness/deerflow/persistence/migrations/versions
cd "$ROOT"
say() { printf '[%s %s] %s\n' "$side" "$(date -u +%H:%M:%S)" "$*"; }
die() { say "STOP: $*"; exit 1; }
note() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*" >>"$ROOT/release.log"; }
image() { echo "momo-$1:$2-amd64"; }
in_image() { docker run --rm --network none --memory 256m --entrypoint "$2" "$(image gateway "$1")" "${@:3}"; }

# The source tree of the running build is always `src`; every other build's tree waits beside it as `src.<commit>`.
settle() {
  local target=$1 here
  if [[ -d src ]]; then
    here=$(cut -c1-8 src/.momo-commit) || return 1
    if [[ $here != "$target" ]]; then
      [[ -d src.$target ]] || { say "source tree for $target is missing"; return 1; }
      mv -T src "src.$here" || return 1
    fi
  fi
  [[ -d src ]] || mv -T "src.$target" src || return 1
  cp src/.momo-commit .release
}
start_and_check() { # <commit>
  local end=$((SECONDS + READY_LIMIT)) began=$SECONDS state
  systemctl reset-failed "$UNIT" >/dev/null 2>&1 || true
  systemctl start --no-block "$UNIT" || return 1
  until python3 -I "$KIT/check.py" ready "$side"; do
    state=$(systemctl is-active "$UNIT" || true)
    if [[ $state == failed ]]; then say "the build $1 did not start"; return 1; fi
    if (( SECONDS >= end )); then say "the build $1 was not ready after ${READY_LIMIT}s"; return 1; fi
    sleep 3
  done
  up_at=$SECONDS
  say "ready after $((SECONDS - began))s, now checking for ${SOAK}s more"
  python3 -I "$KIT/check.py" verify "$side" "$1" "$ROOT/run/before.json" "$SOAK"
}
stop_app() {
  systemctl stop "$UNIT" || true
  # A start that failed halfway leaves its other parts running, and systemd skips the stop step for those.
  ops/stack.sh down || true
  [[ -z $(docker ps -q --filter "name=^$NAME-") ]] || { say "some parts of the app would not stop"; return 1; }
}
copy_db() { # <from dir> <to dir>
  local f
  mkdir -p "$2" || return 1
  for f in deerflow.db deerflow.db-wal deerflow.db-shm; do
    if [[ -e $1/$f ]]; then cp -a --reflink=auto "$1/$f" "$2/$f" || return 1; fi
  done
}
put_db_back() { # the failed build's database is kept, not deleted
  local aside f
  aside=$ROOT/failed-release/$(date -u +%Y%m%dT%H%M%SZ)
  mkdir -p "$aside" || return 1
  for f in deerflow.db deerflow.db-wal deerflow.db-shm; do
    if [[ -e $(dirname "$DB")/$f ]]; then mv "$(dirname "$DB")/$f" "$aside/$f" || return 1; fi
  done
  copy_db "$1" "$(dirname "$DB")" || return 1
  say "database put back from the copy made while the app was stopped; the failed one is in $aside"
}
kept="" stack_swapped=0 up_at=$SECONDS
back_up() { # to $current, whatever state the failed switch left behind
  stop_app || return 1
  if [[ -n $kept ]]; then put_db_back "$kept" || return 1; fi
  if (( stack_swapped )); then cat ops/stack.sh.before-release-tool >ops/stack.sh || return 1; fi
  settle "$current" || return 1
  start_and_check "$current"
}
finished() { if [[ -e .unfinished ]]; then unlink .unfinished; fi; }
take_over() { # one release or backup at a time
  exec 8>release.lock
  flock -n 8 || die "a backup or another release is running"
}
stand_down() { # the watchdog leaves the app alone until this script ends
  : >MAINTENANCE
  trap 'unlink "$ROOT/MAINTENANCE"' EXIT
}

current=$(cut -c1-8 .release)
if [[ $act == back && -s .unfinished ]]; then
  read -r current kept <.unfinished || true
  [[ $side == test || ${MOMO_LIVE_OK:-} == "$current" ]] || die "going back on live needs the owner's go for exactly $current"
  take_over
  stand_down
  say "the last switch did not finish, starting $current again"
  if back_up; then
    finished
    note "recovered, $current is back"
    say "DONE: $current is running and passed every check"
    exit 0
  fi
  say "$current is still not healthy. A person is needed now."
  exit 4
fi
case $act in
  state)
    if [[ -s .unfinished ]]; then say "THE LAST SWITCH DID NOT FINISH. Run back to start $(cut -c1-8 .unfinished) again"; fi
    say "running $current, before it $(cat .before-release 2>/dev/null || echo none)$([[ -e MAINTENANCE ]] && echo ', MAINTENANCE is on')"
    tail -5 release.log 2>/dev/null || true
    exit 0 ;;
  switch) ;;
  back)
    [[ -s .before-release ]] || die "there is no earlier build to return to"
    want=$(cat .before-release) ;;
  *) die "unknown action" ;;
esac
[[ $want =~ ^[0-9a-f]{8,40}$ ]] || die "give the commit, 8 or more characters"
want=${want:0:8}

# ---- Refuse early. Nothing has changed yet.
[[ ! -s .unfinished ]] || die "the last switch did not finish, run back first"
[[ $want != "$current" ]] || { say "$want is already running, nothing to do"; exit 0; }
[[ ! -e MAINTENANCE ]] || die "MAINTENANCE exists: someone is already working on this side"
[[ -s src/.momo-commit ]] || cp .release src/.momo-commit
if [[ ! -d src.$want ]]; then
  source=$KIT/../builds/$want/source.tar
  [[ -s $source ]] || die "$want has not been sent to this server"
  unpack=$(mktemp -d "$ROOT/.unpack.XXXXXX")
  tar --no-same-owner -xf "$source" -C "$unpack"
  chmod 755 "$unpack"
  [[ $(cut -c1-8 "$unpack/.momo-commit") == "$want" ]] || die "the source sent for $want is not $want"
  mv -T "$unpack" "src.$want"
fi
free=$(df -Pm "$ROOT" | awk 'NR==2{print $4}')
need=$(( ${MOMO_MIN_FREE_MIB:-10240} + 2 * $(du -m "$DB" | cut -f1) ))
(( free >= need )) || die "only $free MiB free, this needs $need"
for n in gateway frontend; do
  built=$KIT/../builds/$want
  if ! docker image inspect "$(image $n "$want")" >/dev/null 2>&1; then
    [[ -s $built/$n.tar.zst ]] || die "the $n image for $want is not on this server"
    say "loading the $n image"
    zstd -dqc "$built/$n.tar.zst" | docker load >/dev/null || die "the $n image did not load"
  fi
  # An image that came through this tool must be exactly the one the build machine recorded.
  if [[ -s $built/images.json ]]; then
    id=$(docker image inspect "$(image $n "$want")" --format '{{.Id}}')
    grep -qF "\"$n\": \"$id\"" "$built/images.json" || die "the $n image is not the one that was built"
  fi
done
if [[ $side == live ]]; then
  [[ ${MOMO_LIVE_OK:-} == "$want" ]] || die "a live release needs the owner's go for exactly $want"
  [[ $act == back ]] || python3 -I "$KIT/check.py" receipt "$want" || die "$want has not passed on the test copy with these exact images"
  # Three code files on the live server cover the ones inside the image. If the new build changed one, the live copy
  # would silently hide that change.
  while read -r file; do
    # shellcheck disable=SC2016
    a=$(in_image "$current" sh -c 'sha256sum "$1" 2>/dev/null || true' sh "$file"); b=$(in_image "$want" sh -c 'sha256sum "$1" 2>/dev/null || true' sh "$file")
    [[ $a == "$b" ]] || die "$file changed in $want but the live server covers it with its own copy: merge that first"
  done < <(sed -n 's#^ *- /opt/momobot/code/[^:]*\.py:\(/app/[^:]*\):ro$#\1#p' compose.pc.yaml)
  diff -rq src/skills "src.$want/skills" 2>/dev/null | sed 's/^/NOTE live uses its own skills folder, so this does not ship by itself: /' || true
  if ! cmp -s "$KIT/live-stack.sh" ops/stack.sh; then
    echo "${MOMO_STACK_SHA:-32efaf41d17b5ea07b3c3389a1fb658bdceb19960e28604d7622fb6ff3595cf6}  ops/stack.sh" | sha256sum -c --status - ||
      die "ops/stack.sh is not the version this tool knows"
  fi
fi
old_schema=$(in_image "$current" ls "$VERSIONS" | grep '\.py$' | sort)
new_schema=$(in_image "$want" ls "$VERSIONS" | grep '\.py$' | sort)
schema=same
[[ $old_schema == "$new_schema" ]] || schema=changed
if [[ -n $(comm -23 <(echo "$old_schema") <(echo "$new_schema")) ]]; then
  die "the database is newer than $want. Going back needs the saved copy in $ROOT/pre-release and would lose newer data, so a person decides"
fi
# Going back must work while the running build is broken, so only a new release needs a healthy start.
[[ $act == back ]] || python3 -I "$KIT/check.py" ready "$side" || die "$current is not healthy now, fix that before a release"
mkdir -p run
python3 -I "$KIT/check.py" snapshot "$side" >run/before.json.new
mv run/before.json.new run/before.json
if [[ ${MOMO_PLAN_ONLY:-0} == 1 ]]; then
  say "PLAN: $current to $want, database format $schema, all checks before the switch passed. Its files are in place, the running app was not touched"
  exit 0
fi

if [[ $act == switch ]]; then
  say "backup first"
  ops/backup.sh || die "the backup failed, nothing was changed"
fi
take_over
waited=$SECONDS
until python3 -I "$KIT/check.py" idle "$side"; do
  (( SECONDS - waited < IDLE_LIMIT )) || die "someone is still chatting after ${IDLE_LIMIT}s, nothing was changed"
  sleep 10
done

# ---- From here the app is down until the new or the old build is healthy.
stand_down
echo "$current" >.unfinished
note "start $current -> $want schema=$schema"
down=$SECONDS up_at=$SECONDS
say "stopping $current"
new_is_up() {
  # First, so that even the first release stops the app the quick and clean way.
  if [[ $side == live ]] && ! cmp -s "$KIT/live-stack.sh" ops/stack.sh; then
    cp -p ops/stack.sh ops/stack.sh.before-release-tool || return 1
    stack_swapped=1
    cat "$KIT/live-stack.sh" >ops/stack.sh || return 1
  fi
  stop_app || return 1
  if [[ $schema == changed ]]; then
    kept=$ROOT/pre-release/$current-to-$want-$(date -u +%Y%m%dT%H%M%SZ)
    say "this build changes the database format, so the stopped database is copied first"
    copy_db "$(dirname "$DB")" "$kept" || { kept=""; return 1; }
    echo "$current $kept" >.unfinished
  fi
  settle "$want" || return 1
  say "starting $want"
  start_and_check "$want"
}
if new_is_up; then
  echo "$current" >.before-release
  finished
  note "ok $current -> $want"
  if [[ $side == test ]]; then python3 -I "$KIT/check.py" write-receipt "$want"; fi
  say "DONE: $want is running and passed every check. Out of service for $((up_at - down))s"
  exit 0
fi

say "RETURNING to $current"
docker logs --tail 400 "$NAME-gateway" >"run/failed-$want-$(date -u +%H%M%S).log" 2>&1 || true
if back_up; then
  finished
  note "returned $want failed, $current is back"
  say "RETURNED: $want failed, $current is running and healthy again. Out of service for $((up_at - down))s"
  exit 3
fi
note "RETURN-FAILED $want then $current"
say "THE RETURN FAILED and $current is not healthy. A person is needed now. Running back tries the return again."
exit 4
