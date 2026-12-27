#!/bin/bash
# Runs the satellite's setup (packaging/satellite/setup) as an administrator would, for a system
# user with no login shell, as a display's kiosk user is. The microphone and speaker are virtual,
# so this shows that the parts fit together, not that it hears well.
#
# It creates a user, installs packages and changes services: for a throwaway CI machine only.
set -euo pipefail
if [ "${CI:-}" != true ] || [ "$(id -u)" != 0 ]; then
	echo "satellite_test.sh changes the machine it runs on: only for CI, as root" >&2
	exit 2
fi
root=$(cd "$(dirname "$0")/.." && pwd)
setup=$root/packaging/satellite/setup
etc=/etc/seneschal-satellite
export DEBIAN_FRONTEND=noninteractive

step() { printf '\n#### %s\n' "$*"; }
compose() { docker compose --project-directory "$etc" "$@"; }
finish() {
	local status=$?
	if [ "$status" != 0 ]; then
		echo "#### Failed: logs"
		systemctl --no-pager status seneschal-satellite.service || true
		compose logs --tail 80 satellite || true
		journalctl --no-pager --lines 25 _UID="$(id -u kiosk)" || true
	fi
	exit "$status"
}
trap finish EXIT

# What the setup needs from Debian 13, which this machine is not: checked beside the rest.
debian() {
	local packages
	packages=$(sed -n 's/^docker_packages="\(.*\)"$/\1/p' "$setup")
	docker run --rm debian:trixie-slim sh -euc "
		apt-get update -qq
		apt-get install -y -qq --no-install-recommends $packages \
			pipewire pipewire-pulse wireplumber >/dev/null
		docker compose version
		command -v pw-cli
		command -v pipewire-pulse
		command -v wireplumber
		ls /usr/lib/*/spa-0.2/aec/libspa-aec-webrtc.so"
}
debian >/tmp/debian.log 2>&1 &
debian_check=$!

step "A kiosk user with a virtual microphone and speaker"
bash -n "$setup"
shellcheck "$setup" "$0"
apt-get update -qq
apt-get install -y -qq --no-install-recommends \
	pipewire pipewire-pulse pipewire-bin wireplumber libspa-0.2-modules pulseaudio-utils >/dev/null
# GitHub's machines give every user's session the runner's own runtime directory.
sed -i '/^XDG_RUNTIME_DIR=/d;/^DBUS_SESSION_BUS_ADDRESS=/d' /etc/environment
useradd --system --create-home --home-dir /var/lib/kiosk --shell /usr/sbin/nologin kiosk
usermod -aG audio kiosk
uid=$(id -u kiosk)
conf=/var/lib/kiosk/.config/pipewire/pipewire.conf.d
runuser -u kiosk -- mkdir -p "$conf"
runuser -u kiosk -- tee "$conf/10-virtual.conf" >/dev/null <<'EOF'
context.objects = [
  { factory = adapter args = { factory.name = support.null-audio-sink node.name = test_speaker
      node.description = "Test speaker" media.class = Audio/Sink audio.position = [ FL FR ] } }
  { factory = adapter args = { factory.name = support.null-audio-sink node.name = test_mic
      node.description = "Test microphone" media.class = Audio/Source/Virtual audio.position = [ MONO ] } }
]
EOF

as_kiosk() { runuser -u kiosk -- env XDG_RUNTIME_DIR="/run/user/$uid" HOME=/var/lib/kiosk "$@"; }
# Asks the satellite its name over its encrypted API, with the client Home Assistant uses.
asks() {
	compose exec -T satellite /app/.venv/bin/python - "$1" <<'EOF'
import asyncio, socket, sys
from aioesphomeapi import APIClient

async def main() -> None:
    key = open("/app/configuration/encryption.key").read().strip()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.connect(("192.0.2.1", 9))
        host = probe.getsockname()[0]
    client = APIClient(host, 6053, None, noise_psk=key)
    await asyncio.wait_for(client.connect(login=True), 20)
    info = await client.device_info()
    await client.disconnect()
    print(info.name, info.mac_address)
    assert sys.argv[1] in (info.name, info.friendly_name), info

asyncio.run(main())
EOF
}
# The satellite's process records from NAME, as the sound server sees it.
records_from() {
	local source
	for _ in $(seq 60); do
		source=$(as_kiosk pactl list short sources | awk -v n="$1" '$2 == n { print $1 }')
		if [ -n "$source" ] &&
			[ -n "$(as_kiosk pactl list short source-outputs | awk -v s="$source" '$2 == s')" ]; then
			return 0
		fi
		sleep 1
	done
	as_kiosk pactl list source-outputs
	return 1
}

step "Set up"
"$setup" --user kiosk --name test-hub | tee /tmp/setup.log
key=$("$setup" --key)
[ "${#key}" = 44 ]
# The key is shown only to whoever asks for it.
if grep -Fq "$key" /tmp/setup.log; then exit 1; fi
"$setup" --list | tee /tmp/list.log
grep -q "test_mic  (Test microphone)" /tmp/list.log
grep -q "test_speaker  (Test speaker)" /tmp/list.log
asks test-hub
records_from aec_mic
# The canceller hears what the default speaker plays, and has not replaced it.
[ "$(as_kiosk pactl get-default-sink)" = test_speaker ]
as_kiosk pw-link --links | tee /tmp/links.log
grep -q "test_speaker:monitor" /tmp/links.log

step "It listens while the wake word's sound plays"
[[ $(compose exec -T satellite pgrep -af linux_voice_assistant) == *--listen-during-wake-sound* ]]

step "The container sees the sound's folder and no more of the session"
compose exec -T satellite sh -c "test -S /run/user/$uid/pulse/native && ! test -e /run/user/$uid/bus"

step "Debian 13 has what the setup needs"
wait "$debian_check" || {
	cat /tmp/debian.log
	exit 1
}
tail -n 6 /tmp/debian.log

step "The user's whole session restarts"
systemctl restart "user@$uid.service"
for _ in $(seq 60); do systemctl is-active --quiet seneschal-satellite.service && break; sleep 1; done
records_from aec_mic
asks test-hub

step "Docker stops and starts, as at a reboot"
systemctl stop docker.service docker.socket
systemctl start docker.service
for _ in $(seq 60); do systemctl is-active --quiet seneschal-satellite.service && break; sleep 1; done
records_from aec_mic

step "Run again: nothing is lost"
echo "MIC_NOISE_SUPPRESSION=3" >>"$etc/.env"
mac=$(grep ^MAC_ADDRESS= "$etc/.env")
"$setup" --mic test_mic --echo-cancel no
grep -Fxq "$mac" "$etc/.env"
grep -Fxq "MIC_NOISE_SUPPRESSION=3" "$etc/.env"
grep -Fxq "CLIENT_NAME=test-hub" "$etc/.env"
[ "$("$setup" --key)" = "$key" ]
records_from test_mic
"$setup" --echo-cancel yes
records_from aec_mic
if "$setup" --mic no_such_mic; then exit 1; fi
grep -Fxq "MICROPHONE=test_mic" "$etc/setup.conf"

step "Remove"
"$setup" --remove
[ ! -e "$etc" ] && [ ! -e /etc/systemd/system/seneschal-satellite.service ]
[ ! -e "$conf/60-seneschal-satellite.conf" ] && [ -e "$conf/10-virtual.conf" ]
[ -z "$(docker ps --all --quiet --filter name=seneschal-satellite)" ]
echo "The satellite's setup works"
