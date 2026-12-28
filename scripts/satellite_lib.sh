#!/bin/bash
# What the tests of the satellite's setup share: a kiosk-like user with a virtual microphone and
# speaker, and ways to ask the satellite and its sound server how things are.
# shellcheck disable=SC2034 # its variables are for the tests

export DEBIAN_FRONTEND=noninteractive
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
setup=$root/packaging/satellite/setup
etc=/etc/seneschal-satellite

step() { printf '\n#### %s\n' "$*"; }
must_fail() { # COMMAND...
	if "$@"; then
		echo "this should have failed: $*" >&2
		return 1
	fi
}

# A system user with no login shell, as a display's kiosk user is.
make_kiosk() {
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
}
as_kiosk() { runuser -u kiosk -- env XDG_RUNTIME_DIR="/run/user/$uid" HOME=/var/lib/kiosk "$@"; }

# Asks the satellite its name over its encrypted API, with the client Home Assistant uses. The test
# defines `satellite_python`, which runs the satellite's own Python.
asks() { # NAME KEY-FILE
	satellite_python - "$1" "$2" <<'EOF'
import asyncio, socket, sys
from aioesphomeapi import APIClient

async def main() -> None:
    key = open(sys.argv[2]).read().strip()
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
