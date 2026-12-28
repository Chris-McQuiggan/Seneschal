#!/bin/bash
# Runs the satellite's setup without Docker (packaging/satellite/setup --without-docker), in a
# throwaway Debian 13 with systemd: the satellite comes from its makers, as it would on a display hub.
# The microphone and speaker are virtual, so this shows that the parts fit, not that it hears well.
#
# The Debian is a privileged container that this script starts and removes; nothing else changes.
set -euo pipefail

if [ "${1:-}" != inside ]; then
	root=$(cd "$(dirname "$0")/.." && pwd)
	name=seneschal-satellite-test-$$
	docker build --quiet --tag "$name" - >/dev/null <<'EOF'
FROM debian:trixie-slim
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends \
	systemd systemd-sysv dbus dbus-user-session libpam-systemd util-linux procps hostname \
	pipewire pipewire-pulse pipewire-bin wireplumber libspa-0.2-modules pulseaudio-utils >/dev/null
CMD ["/sbin/init"]
EOF
	trap 'docker rm --force "$name" >/dev/null 2>&1; docker image rm "$name" >/dev/null 2>&1' EXIT
	docker run --detach --name "$name" --privileged --cgroupns=private --tmpfs /run --tmpfs /tmp \
		--volume "$root:/seneschal:ro" "$name" >/dev/null
	for _ in $(seq 30); do
		[[ $(docker exec "$name" systemctl is-system-running 2>/dev/null) == @(running|degraded) ]] && break
		sleep 1
	done
	docker exec "$name" /seneschal/scripts/satellite_direct_test.sh inside
	exit
fi

# shellcheck source=scripts/satellite_lib.sh
. "$(dirname "$0")/satellite_lib.sh"
me=seneschal-satellite
lib=/var/lib/seneschal-satellite
key_file=$lib/data/encryption.key
tested=$(sed -n 's/^tested=//p' "$setup")
version() { "$setup" --status | sed -n 's/^version=//p'; }
satellite_python() { runuser -u "$me" -- "$lib/releases/$(version)/.venv/bin/python" "$@"; }
finish() {
	local status=$?
	if [ "$status" != 0 ]; then
		echo "#### Failed: logs"
		systemctl --no-pager status seneschal-satellite.service || true
		journalctl --no-pager --lines 60 --output cat -u seneschal-satellite.service || true
		journalctl --no-pager --lines 25 _UID="$(id -u kiosk)" || true
	fi
	exit "$status"
}
trap finish EXIT
# Runs a shell command as the satellite's own process sees the computer.
in_satellite() {
	local pid
	pid=$(systemctl show --property=MainPID --value seneschal-satellite.service)
	nsenter --target "$pid" --mount -- setpriv --reuid "$me" --regid "$me" --clear-groups sh -c "$1"
}

step "A kiosk user with a virtual microphone and speaker"
make_kiosk

step "Set up"
"$setup" --without-docker --user kiosk --name test-hub | tee /tmp/setup.log
key=$("$setup" --key)
[ "${#key}" = 44 ]
must_fail grep -Fq "$key" /tmp/setup.log
must_fail sh -c "journalctl -u seneschal-satellite.service | grep -Fq '$key'"
asks test-hub "$key_file"
records_from aec_mic
[ "$(version)" = "$tested" ]
must_fail command -v docker

step "It runs as a user of its own, who reaches the sound and nothing else"
pid=$(systemctl show --property=MainPID --value seneschal-satellite.service)
[ "$(stat -c %U "/proc/$pid")" = "$me" ]
[ "$(sed -n 's/^NoNewPrivs:\t//p' "/proc/$pid/status")" = 1 ]
in_satellite "test -S /run/$me/native"
in_satellite "test -r $key_file"
for closed in "ls /run/user/$uid" "ls /var/lib/kiosk/.config" "touch $lib/releases/x" "touch $etc/x" \
	"touch $lib/releases/$tested/x" "cat /etc/shadow"; do
	must_fail in_satellite "$closed" 2>/dev/null
done

step "The user's whole session restarts"
systemctl restart "user@$uid.service"
records_from aec_mic
asks test-hub "$key_file"

step "Run again: nothing is lost"
echo "MIC_NOISE_SUPPRESSION=3" >/tmp/more
sed -i '/^MIC_NOISE_SUPPRESSION=/d' "$etc/.env" && cat /tmp/more >>"$etc/.env"
mac=$(grep ^MAC_ADDRESS= "$etc/.env")
"$setup" --mic test_mic --echo-cancel no
grep -Fxq "$mac" "$etc/.env"
grep -Fxq "MIC_NOISE_SUPPRESSION=3" "$etc/.env"
[ "$("$setup" --key)" = "$key" ]
[ "$(version)" = "$tested" ]
records_from test_mic

step "Another version, and back"
"$setup" --check | tee /tmp/check.log
grep -Eq '^newest=[0-9]+\.[0-9]+' /tmp/check.log
"$setup" --update 2.2.0 | tee /tmp/update.log
grep -q "was not tested" /tmp/update.log
[ "$(version)" = 2.2.0 ]
asks test-hub "$key_file"
"$setup" --back
[ "$(version)" = "$tested" ]
[ "$("$setup" --key)" = "$key" ]

step "A version that does not exist, and one that does not start: the satellite stays"
must_fail "$setup" --update 99.0.0
asks test-hub "$key_file"
runuser -u "$me" -- mkdir -p "$lib/releases/0.0.1/wakewords/internal"
runuser -u "$me" -- sh -c "echo 'exit 1' >$lib/releases/0.0.1/docker-entrypoint.sh; touch $lib/releases/0.0.1/.ready"
must_fail "$setup" --update 0.0.1
[ "$(version)" = "$tested" ]
[ ! -e "$lib/releases/0.0.1" ]
asks test-hub "$key_file"

step "Remove"
"$setup" --echo-cancel yes >/dev/null
"$setup" --remove
[ ! -e "$etc" ] && [ ! -e "$lib" ] && [ ! -e /etc/systemd/system/seneschal-satellite.service ]
[ ! -e "$conf/60-seneschal-satellite.conf" ] && [ -e "$conf/10-virtual.conf" ]
must_fail getent passwd "$me"

step "A display that offers its own speaker and microphone"
# The kiosk's sound server also listens in a folder made for the satellite.
install -d -o kiosk -g kiosk -m 0755 /run/hub-sound
runuser -u kiosk -- mkdir -p /var/lib/kiosk/.config/pipewire/pipewire-pulse.conf.d
runuser -u kiosk -- tee /var/lib/kiosk/.config/pipewire/pipewire-pulse.conf.d/offer.conf >/dev/null <<'EOF'
pulse.properties = {
  server.address = [ "unix:native" { address = "unix:/run/hub-sound/native" client.access = "restricted" } ]
}
EOF
loginctl enable-linger kiosk
systemctl restart "user@$uid.service"
for _ in $(seq 30); do as_kiosk pactl info >/dev/null 2>&1 && [ -S /run/hub-sound/native ] && break; sleep 1; done
must_fail "$setup" --sound-from /run/hub-sound/native
before=$(find /var/lib/kiosk/.config -type f | sort)
"$setup" --without-docker --sound-from /run/hub-sound/native --name test-hub --mic test_mic
asks test-hub "$key_file"
records_from test_mic
[ "$(find /var/lib/kiosk/.config -type f | sort)" = "$before" ]
must_fail "$setup" --echo-cancel yes
"$setup" --remove
[ "$(find /var/lib/kiosk/.config -type f | sort)" = "$before" ]
[ ! -e "$lib" ]
echo "The satellite's setup works without Docker"
