#!/usr/bin/env bash
# Runs on the build machine, never on the production server and never on the Mac.
#   build.sh <full sha>   reads a `git archive` of that commit on stdin, writes two image files.
set -euo pipefail
umask 077
sha=${1:-}
[[ $sha =~ ^[0-9a-f]{40}$ ]] || { echo "usage: build.sh <40-character commit>" >&2; exit 2; }
out=${MOMO_BUILD_DIR:-$HOME/momo-release}/$sha
free=$(df -Pm "$HOME" | awk 'NR==2{print $4}')
(( free >= ${MOMO_BUILD_MIN_FREE_MIB:-25600} )) || { echo "STOP: only $free MiB free on the build machine"; exit 1; }
if [[ -s $out/images.json ]]; then echo "already built"; cat "$out/images.json"; exit 0; fi
mkdir -p "$out"
src=$(mktemp -d "$out/src.XXXXXX")
tar -xf - -C "$src"
[[ -f $src/backend/Dockerfile && -f $src/frontend/Dockerfile ]] || { echo "STOP: that commit has no Dockerfiles"; exit 1; }
builder=${MOMO_BUILDER:-momo-release}
# A capped builder, so a build cannot take the whole machine.
docker buildx inspect "$builder" >/dev/null 2>&1 ||
  docker buildx create --name "$builder" --driver docker-container \
    --driver-opt memory=7g,memory-swap=7g,cpu-quota=600000,cpu-period=100000 >/dev/null
for name in gateway frontend; do
  target=()
  file=backend/Dockerfile
  if [[ $name == frontend ]]; then file=frontend/Dockerfile; target=(--target prod); fi
  docker buildx build --builder "$builder" --platform linux/amd64 --provenance=false --progress=plain \
    --label "org.opencontainers.image.revision=$sha" --metadata-file "$out/$name.meta" \
    -f "$src/$file" "${target[@]}" -t "momo-$name:${sha:0:8}-amd64" \
    --output "type=docker,dest=$out/$name.tar" "$src" >"$out/$name.log" 2>&1 ||
    { echo "BUILD FAILED: $name"; tail -25 "$out/$name.log"; exit 5; }
  zstd -q -T4 -f --rm "$out/$name.tar"
done
python3 - "$out" "$sha" <<'P'
import json, pathlib, sys
out, sha = pathlib.Path(sys.argv[1]), sys.argv[2]
ids = {n: json.loads((out / f"{n}.meta").read_text())["containerimage.config.digest"] for n in ("gateway", "frontend")}
text = json.dumps({"sha": sha, **ids})
(out / "images.json").write_text(text + "\n")
print(text)
P
