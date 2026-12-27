#!/usr/bin/env bash
# Smoke-test a built image: start it with the sample data and wait for a rendered dashboard.jpg.
# Prints the container logs, and fails if the container exits or nothing renders in time.
#
#   scripts/smoke_image.sh IMAGE        (SMOKE_TIMEOUT=seconds, default 60)
set -euo pipefail
image=${1:?usage: scripts/smoke_image.sh IMAGE}
repo=$(cd "$(dirname "$0")/.." && pwd)

work=$(mktemp -d)
cid=
cleanup() {
  [ -z "$cid" ] || docker rm -f "$cid" >/dev/null 2>&1 || true
  rm -rf "$work" || true
}
trap cleanup EXIT

fail() {
  echo "--- container logs"
  docker logs "$cid" 2>&1 || true
  echo "smoke test FAILED: $1" >&2
  exit 1
}

mkdir "$work/data"
cp "$repo/examples/sample.json" "$work/data/data.json"
chmod -R a+rwX "$work/data"     # the container runs as a different user

# pull first, so a slow download doesn't count towards the timeout
docker image inspect "$image" >/dev/null 2>&1 || docker pull -q "$image"

# a random localhost port, so this can also run next to a live dashboard
cid=$(docker run -d -p 127.0.0.1::8097 -v "$work/data:/data" -e KIDS=Ada,Max "$image")
addr=$(docker port "$cid" 8097/tcp 2>/dev/null | head -n 1) || true

deadline=$((SECONDS + ${SMOKE_TIMEOUT:-60}))
until [ -n "$addr" ] && curl -sf -m 5 -o "$work/dashboard.jpg" "http://$addr/dashboard.jpg" && [ -s "$work/dashboard.jpg" ]; do
  [ "$(docker inspect -f '{{.State.Running}}' "$cid")" = true ] || fail "the container exited before rendering dashboard.jpg"
  [ "$SECONDS" -lt "$deadline" ] || fail "no dashboard.jpg after ${SMOKE_TIMEOUT:-60}s"
  sleep 1
done

echo "--- container logs"
docker logs "$cid" 2>&1
echo "smoke test passed: dashboard.jpg is $(wc -c <"$work/dashboard.jpg" | tr -d ' ') bytes"
