#!/usr/bin/env bash
# Run the core against a real Home Assistant (ADR-021 point 3): start a throwaway one in a
# container, run the end-to-end tests against it, and remove it.
#
#   scripts/ha_test.sh [IMAGE]
#
# Needs Docker on Linux (the container uses the host's network) and `uv sync --all-packages`. The
# image is Home Assistant's 2027.1 development build, pinned, until 2027.1 is released.
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
image=${1:-ghcr.io/home-assistant/home-assistant@sha256:8157e28281b9b565a0ce61abcf12a7162343fd2692a37201901eff43a9df83bd}
url=http://127.0.0.1:8130
name=seneschal-ha-test-$$

cleanup() { docker rm --force --volumes "$name" >/dev/null 2>&1 || true; }
trap cleanup EXIT

docker create --name "$name" --network host "$image" >/dev/null
docker cp "$root/server/tests/e2e/home-assistant/." "$name:/config"
docker start "$name" >/dev/null

for _ in $(seq 1 90); do
	curl --silent --fail --output /dev/null "$url/api/onboarding" && break
	sleep 2
done
if ! curl --silent --fail --output /dev/null "$url/api/onboarding"; then
	docker logs "$name" 2>&1 | tail -n 100
	echo "Home Assistant did not start" >&2
	exit 1
fi

if ! (cd "$root" && SENESCHAL_E2E_HA_URL=$url uv run --frozen pytest server/tests/e2e); then
	docker logs "$name" 2>&1 | tail -n 100
	exit 1
fi
