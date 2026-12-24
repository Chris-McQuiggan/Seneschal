#!/usr/bin/env bash
# Install the core from its image with the compose file, and upgrade it in place (ADR-020
# point 6). With a git ref, the core is first installed from that ref's image, then upgraded to
# this checkout's on the same volumes; without one, this checkout's is only installed.
#
#   scripts/image_test.sh [BASE_REF]
#
# Only the core starts: no speaker ID service, so no model is downloaded, and no Home Assistant,
# so the core runs degraded. It must report itself healthy, keep its install across the upgrade
# (the same TLS certificate, made once at the first start) and log no traceback.
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
base_ref=${1:-}
work=$(mktemp -d)
project=seneschal-image-test
images=()

compose() {
	docker compose -p "$project" -f "$work/compose.yaml" "$@"
}

cleanup() {
	compose down --volumes --remove-orphans >/dev/null 2>&1 || true
	for image in "${images[@]}"; do
		docker image rm "$image" >/dev/null 2>&1 || true
	done
	if [ -d "$work/base" ]; then
		git -C "$root" worktree remove --force "$work/base" >/dev/null 2>&1 || true
	fi
	rm -rf "$work"
}
trap cleanup EXIT

# The compose file as shipped, beside its .env and secret, with images built here.
cp "$root/packaging/compose.yaml" "$work/compose.yaml"
cat >"$work/.env" <<'EOF'
SENESCHAL_HA_URL=http://homeassistant.example:8123
SENESCHAL_ANNOUNCE=off
EOF
: >"$work/ha_token"

build() { # ref-dir tag
	docker build --file "$1/packaging/Dockerfile" --tag "$2" "$1"
	images+=("$2")
}

start() { # tag
	SENESCHAL_IMAGE=$1 compose up --detach --no-build seneschal
	local container logs status=""
	container=$(SENESCHAL_IMAGE=$1 compose ps --quiet seneschal)
	for _ in $(seq 1 60); do
		status=$(docker inspect --format '{{.State.Health.Status}}' "$container")
		[ "$status" = healthy ] && break
		sleep 2
	done
	if [ "$status" != healthy ]; then
		compose logs seneschal
		echo "the core from $1 did not become healthy ($status)" >&2
		exit 1
	fi
	# Read whole first: `grep -q` stops at a match, which with pipefail would fail the pipe and
	# hide the traceback.
	logs=$(compose logs seneschal)
	if grep -q Traceback <<<"$logs"; then
		echo "$logs"
		echo "the core from $1 logged a traceback" >&2
		exit 1
	fi
	echo "the core from $1 is healthy"
}

certificate() {
	compose exec -T seneschal python -c \
		"import hashlib; print(hashlib.sha256(open('/data/tls/certificate.pem','rb').read()).hexdigest())"
}

if [ -n "$base_ref" ]; then
	git -C "$root" worktree add --detach "$work/base" "$base_ref" >/dev/null
	build "$work/base" seneschal:image-test-base
	start seneschal:image-test-base
	before=$(certificate)
fi

build "$root" seneschal:image-test
start seneschal:image-test
compose exec -T seneschal test -s /data/admin-setup-code

if [ -n "$base_ref" ]; then
	after=$(certificate)
	if [ "$before" != "$after" ]; then
		echo "the upgrade did not keep the install: its certificate changed" >&2
		exit 1
	fi
	echo "upgraded from $base_ref, keeping the install"
fi
