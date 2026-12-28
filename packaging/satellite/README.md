# Making a computer a voice satellite

This turns a Linux computer with a microphone and a speaker into a voice satellite for Home
Assistant. It can be a computer that already shows something in a room, such as a dashboard in kiosk
mode: the satellite runs beside it and shares its sound.

It runs [Linux Voice Assistant](https://github.com/OHF-Voice/linux-voice-assistant), the Open Home
Foundation's own satellite, unchanged. Seneschal adds only the settings and the setup (design 3.6).
There are two ways to run it: in its makers' Docker image, or [without Docker](#without-docker).

## What you need

- **Debian 13 or Raspberry Pi OS** (64-bit), with PipeWire, which a desktop or a kiosk usually has.
  The setup installs Docker from Debian if there is none and you do not choose to do without. On
  another distribution, install Docker with its Compose plugin first.
- **A microphone.** One made for speech across a room, such as a USB conference speakerphone or a
  microphone array, hears far better than a laptop's own.
- **An administrator's account** on the computer, and one on Home Assistant.

## Set it up

1. Copy this folder to the computer. From the repository:

   ```sh
   curl -L https://github.com/Chris-McQuiggan/Seneschal/archive/refs/heads/dev.tar.gz | tar -xz
   cd Seneschal-dev/packaging/satellite
   ```

2. Run the setup, with the name that Home Assistant should show:

   ```sh
   sudo ./setup --name kitchen-hub
   ```

   To do without Docker, add `--without-docker`.

   It shares the sound of whoever is signed in at the computer's screen, which is the kiosk's user on
   a kiosk. To choose another user, add `--user NAME`. Sound that is playing stops for a moment.
3. In Home Assistant, open **Settings > Devices & services** and add the ESPHome device it has
   discovered. Enter its key when asked: `sudo ./setup --key` shows it.
4. Give the device its room. In its ESPHome entry's options, allow the device to perform Home
   Assistant actions, so that it gets its timers back after a restart.
5. In Seneschal, open **Devices** and choose the satellite's wake words and characters.

Then say the wake word and ask for the time.

## Choosing the microphone

The satellite uses the microphone that the computer's sound settings use. To choose one:

```sh
sudo ./setup --list
sudo ./setup --mic alsa_input.usb-Example_Speakerphone-00.mono-fallback
```

A run of the setup keeps every choice that it is not given.

## Echo cancellation

A microphone also hears the speaker beside it. The setup therefore turns on PipeWire's echo
cancellation, which takes the sound of the computer's current speaker out of what the satellite
hears. It follows the choice of speaker, so a kiosk's own sound settings keep working. It cannot
remove sound from another device in the room, such as a television.

A speakerphone or microphone array that cancels echo itself does it better alone:

```sh
sudo ./setup --echo-cancel no
```

## Without Docker

```sh
sudo ./setup --without-docker --name kitchen-hub
```

This suits a computer that does nothing else with Docker, such as a display. It fetches the release from
its makers' project on GitHub, and what that needs from the Python package index, about 130 MB in all. It
needs Debian 13, Raspberry Pi OS or another system made from Debian, on a 64-bit processor.

The satellite then runs as a user of its own, `seneschal-satellite`, that can reach its own files, the
network and the sound, and nothing else. The setup never runs as root anything that it downloaded.

| Command                         | What it does                                                                              |
| ------------------------------- | ----------------------------------------------------------------------------------------- |
| `sudo ./setup --status`         | Says whether it runs, its version, the one before, and the one this setup was tested with |
| `sudo ./setup --check`          | The same, and the newest version its makers have released                                 |
| `sudo ./setup --update`         | Moves to the version this setup was tested with                                           |
| `sudo ./setup --update VERSION` | Moves to another version, which was not tested with this setup                            |
| `sudo ./setup --back`           | Returns to the version before                                                             |

Nothing updates by itself. If a new version does not start, the one before runs again.

To change from one way to the other, use `--remove` first. Home Assistant then sees a satellite with a new
key, so delete the old device there.

### Sound that a display offers

A display that controls its own sound can offer the satellite a speaker and a microphone through a
PulseAudio socket, which PipeWire can make. The setup then changes no sound settings, and the display
decides how loud the satellite is, what is lowered while it speaks, and how echo is cancelled:

```sh
sudo ./setup --without-docker --sound-from /run/example-display/sound/native
```

The socket needs a folder of its own that any user may enter. The satellite uses the socket's default
speaker, and its default microphone unless `--mic` names another.

## If something is wrong

| What happens                             | What to do                                                                                                                                                                |
| ---------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| "nobody is signed in at the screen"      | Name the user whose sound to share with `--user`. For a kiosk, it is the user its service runs as.                                                                        |
| Home Assistant does not find it          | Add **ESPHome** by hand with the computer's address and port 6053. If they are on different networks, or the computer has a firewall, let Home Assistant reach that port. |
| It does not hear the wake word           | Run `sudo ./setup --list`, and choose the right microphone with `--mic`. Then try with `--echo-cancel no`.                                                                |
| It hears, but there is no sound          | Check that other sound plays on the computer. The satellite plays through the same speaker.                                                                               |
| It answers itself, or wakes during music | Keep echo cancellation on, and move the microphone away from the speaker.                                                                                                 |
| A reply comes about 15 seconds late      | In Home Assistant, turn off the **Voice Support** integration unless you use its wake word check.                                                                         |
| Anything else                            | Read its log: `sudo docker compose --project-directory /etc/seneschal-satellite logs satellite`, or without Docker `sudo journalctl -u seneschal-satellite`               |

## Updating and removing

With Docker, copy the newer folder to the computer and run `sudo ./setup` in it. The version of Linux
Voice Assistant is pinned in [the compose file](compose.yaml), so it changes only then. Without Docker,
use [`--update`](#without-docker).

`sudo ./setup --remove` removes the satellite and what the setup changed, except packages from Debian. Its
settings and key go too, except with Docker: they then stay in Docker's volumes, in case you set it up
again, and the command says how to delete them.

## What it changes

| Where                                            | What                                                                                                                                                                                                      |
| ------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `/etc/seneschal-satellite/`                      | The compose file, its settings (`.env`, where [any other setting](https://github.com/OHF-Voice/linux-voice-assistant/blob/v2.2.1/docs/configuration.md) can be added and is kept) and the setup's choices |
| `seneschal-satellite.service`                    | Starts the satellite at boot once the sound is ready, and again whenever that user's session or Docker restarts                                                                                           |
| The user's `~/.config/pipewire/pipewire.conf.d/` | `60-seneschal-satellite.conf`: the echo cancellation                                                                                                                                                      |
| The user's session (`loginctl enable-linger`)    | Their sound starts at boot and stays when they sign out or the kiosk restarts                                                                                                                             |

Without Docker there is no compose file, and the satellite is in `/var/lib/seneschal-satellite/`: its
versions in `releases`, its settings and key in `data`.

The satellite can use the user's sound and nothing else of theirs. Its connection to Home Assistant
is encrypted with a key made on this computer. It listens for its wake words by itself and sends
sound to Home Assistant only after one.

## Without the setup

For PulseAudio, Podman or a computer you manage yourself: copy [env.example](env.example) to `.env`,
set the user's IDs and runtime directory, and run `docker compose up -d`. Restart it whenever that
user's session restarts. The key is then shown by:

```sh
docker compose exec satellite cat /app/configuration/encryption.key
```
