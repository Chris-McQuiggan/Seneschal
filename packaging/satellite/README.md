# Making a computer a voice satellite

This turns a Linux computer with a microphone and a speaker into a voice satellite for Home
Assistant. It can be a computer that already shows something in a room, such as a dashboard in kiosk
mode: the satellite runs beside it and shares its sound.

It runs [Linux Voice Assistant](https://github.com/OHF-Voice/linux-voice-assistant), the Open Home
Foundation's own satellite, unchanged. Seneschal adds only the settings and the setup (design 3.6).

A display hub that sets up its own satellite does not need this: follow its own guide.

## What you need

- **Debian 13 or Raspberry Pi OS** (64-bit), with PipeWire, which a desktop or a kiosk usually has.
  The setup installs Docker from Debian if there is none. On another distribution, install Docker
  with its Compose plugin first.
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

   It shares the sound of whoever is signed in at the computer's screen, which is the kiosk's user on
   a kiosk. To choose another user, add `--user NAME`. Sound that is playing stops for a moment.
3. In Home Assistant, open **Settings > Devices & services** and add the ESPHome device it has
   discovered. Enter its key when asked: `sudo ./setup --key` shows it.
4. Give the device its room. In its ESPHome entry's options, allow the device to perform Home
   Assistant actions, so that it catches up on its timers after losing the connection.
5. In Seneschal, open **Devices** and choose the satellite's wake words and characters.

Then say the wake word and ask for the time. There is no need to wait for the sound in between: the
satellite listens while it plays.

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

## If something is wrong

| What happens                             | What to do                                                                                                                                                                                                                 |
| ---------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| "nobody is signed in at the screen"      | Name the user whose sound to share with `--user`. For a kiosk, it is the user its service runs as.                                                                                                                         |
| Home Assistant does not find it          | Add **ESPHome** by hand with the computer's address and port 6053. If they are on different networks, or the computer has a firewall, let Home Assistant reach that port.                                                  |
| It does not hear the wake word           | Run `sudo ./setup --list`, and choose the right microphone with `--mic`. Then try with `--echo-cancel no`.                                                                                                                 |
| It hears, but there is no sound          | Check that other sound plays on the computer. The satellite plays through the same speaker.                                                                                                                                |
| It misses or mishears the first words    | It may hear its own sound after the wake word. Keep echo cancellation on, or add the line `LISTEN_DURING_WAKE_SOUND=0` to `/etc/seneschal-satellite/.env` and run the setup again: people then wait for that sound to end. |
| It answers itself, or wakes during music | Keep echo cancellation on, and move the microphone away from the speaker.                                                                                                                                                  |
| A reply comes about 15 seconds late      | In Home Assistant, turn off the **Voice Support** integration unless you use its wake word check.                                                                                                                          |
| A timer cannot be cancelled by voice     | Home Assistant forgets its timers when it restarts. The satellite still rings them: say "stop" then.                                                                                                                       |
| Anything else                            | Read its log: `sudo docker compose --project-directory /etc/seneschal-satellite logs satellite`                                                                                                                            |

## Updating and removing

To update, copy the newer folder and run `sudo ./setup` in it. The version of Linux Voice Assistant
is pinned in [the compose file](compose.yaml), so it changes only then.

`sudo ./setup --remove` removes the satellite and what the setup changed, except Docker. Its
settings and key stay in Docker's volumes, in case you set it up again; the command says how to
delete those too.

## What it changes

| Where                                            | What                                                                                                                                                                                                      |
| ------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `/etc/seneschal-satellite/`                      | The compose file, its settings (`.env`, where [any other setting](https://github.com/OHF-Voice/linux-voice-assistant/blob/v2.2.1/docs/configuration.md) can be added and is kept) and the setup's choices |
| `seneschal-satellite.service`                    | Starts the satellite at boot once the sound is ready, and again whenever that user's session or Docker restarts                                                                                           |
| The user's `~/.config/pipewire/pipewire.conf.d/` | `60-seneschal-satellite.conf`: the echo cancellation                                                                                                                                                      |
| The user's session (`loginctl enable-linger`)    | Their sound starts at boot and stays when they sign out or the kiosk restarts                                                                                                                             |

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
