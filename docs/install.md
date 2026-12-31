# Installing Seneschal

This guide takes you from nothing to a character answering in Home Assistant.

There is no release yet. Until there is one, [build it from the repository](#before-the-first-release).

## What you need

- **Home Assistant 2027.1 or later**, and an administrator's account on it.
- **A computer that is always on**, with Docker and its Compose plugin. A small PC or a Raspberry
  Pi 5 can run everything. A Raspberry Pi 4 can run Seneschal while another computer hears and
  speaks. Home Assistant OS cannot run it yet.
- **A voice satellite**, such as a Home Assistant Voice Preview Edition, or
  [a Linux computer with a microphone and a speaker](../packaging/satellite/README.md). You can
  start without one and type to a character in Home Assistant.

## 1. Prepare Home Assistant

1. Make a user for Seneschal: **Settings > People > Users > Add user**. Do not make it an
   administrator.
2. Sign in as that user, in a private browser window. Open its profile, then **Security**, and
   create a long-lived access token. Copy it: it is shown once.
3. As yourself, choose what your voice can control: **Settings > Voice assistants**, then the
   exposed entities on the **Assist** card.

## 2. Start Seneschal

1. Make a folder, and put the release's `compose.yaml` and `env.example` in it. To be sure they
   are genuine, [check the release](releasing.md#checking-a-release).
2. In that folder, copy the settings file and make a file for the token:

   ```sh
   cp env.example .env
   touch ha_token
   ```

3. In `.env`, set `SENESCHAL_HA_URL` and `SENESCHAL_ALLOWED_HOSTS` to Home Assistant's address.
4. Paste the token into `ha_token` and save it. You can leave the file empty and enter the token
   in Seneschal instead.
5. Start it. If this computer will also hear and speak:

   ```sh
   docker compose --profile whisper --profile piper up -d
   ```

   If another computer does that:

   ```sh
   docker compose up -d
   ```

The settings in `.env` count only at the first start. After that, change them in Seneschal.

## 3. Sign in

1. Open `https://<this computer's address>:8765`. Your browser warns about the certificate,
   because Seneschal made it itself. Continue past the warning.
2. In the folder with `compose.yaml`, read the setup code:

   ```sh
   docker compose exec seneschal cat /data/admin-setup-code
   ```

3. Enter it, and choose a name and password.

## 4. Set it up

On the **Setup** page:

1. Under **Where Seneschal hears and speaks**, choose this computer or another one, and let
   Seneschal look. The first start can take some minutes, while a speech model and a voice are
   downloaded.
2. Under **Set up in Home Assistant**, sign in once as a Home Assistant administrator. For
   Seneschal's address, give this computer's own address, not `localhost`. Seneschal adds your
   character to Home Assistant, then gives the sign-in back. It also makes a calendar for alarms and
   reminders, unless you clear that box.

## 5. Try it

- **By typing:** in Home Assistant, open Assist, choose the character, and ask "what time is it?".
- **By voice:** on Seneschal's **Rooms and satellites** page, choose the character for a satellite's wake word.

Then make it yours: characters and their words on **Characters**, voices it should know on
**People**, and the calendar and weather it lives by on **World**. [The user guide](guide/index.md) goes
through each, and says [what you can ask](guide/talking.md).

## Connect a display

A display such as a [Skyhold](https://github.com/Chris-McQuiggan/Skyhold) wall panel can then be asked
for things by voice: "open the calendar", "pause", "turn it up".

1. On Seneschal's **Displays** page, say what people will call the display and where it is, then
   choose **Pair**. It shows a pairing code once.
2. Paste the code into the display. In Skyhold, add **seneschal** on its admin remote's
   **Configuration** page, paste it there, tick what voice may do, and save.
3. In the display's room, say "open the calendar", or the name of another of its apps.

## Open it by a name

If you have a reverse proxy, such as Nginx Proxy Manager, you can open Seneschal at a name of your
own, without the certificate warning. In Nginx Proxy Manager, add a proxy host with:

| Setting               | Value                                                                    |
| --------------------- | ------------------------------------------------------------------------ |
| Domain name           | The name you want, such as `seneschal.example.com`                       |
| Scheme                | `https`. Seneschal does not answer `http`                                |
| Forward host and port | This computer's address, and `8765`                                      |
| SSL certificate       | One your browser trusts, such as from Let's Encrypt, with **Force SSL**  |

With another proxy, also have it pass on the `Host` header as the browser sent it.

**Passkeys.** Opened by its name, Seneschal offers passkeys on the **Accounts** page: sign in with a
fingerprint, face or PIN instead of your password. They work only at that name, and your password
still works everywhere.

Through a proxy, Seneschal sees everyone at the proxy's address. After several wrong passwords from
anyone, everyone signing in through it has to wait a little.

## Keeping it going

**Back up.** On **Backup**, download a backup with a passphrase. It restores on any install, so
keep the file and the passphrase somewhere else.

**Update.** Back up first. Replace `compose.yaml` with the new release's, then run these with the
same `--profile` options as before:

```sh
docker compose pull
docker compose up -d
```

**Remove.** `docker compose down` stops it and keeps your data. Adding `--volumes` deletes the
data for good.

## When something is wrong

Start with the **Overview** page: it says what is not working or not set up, and links to where you
put it right. **Show every part** lists the rest.

| What you see                                           | What to do                                                                                                                                                                                                                                                                              |
| ------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Home Assistant does not find the character             | Expected with Docker's usual networking, which discovery does not cross. **Set up in Home Assistant** adds it by address                                                                                                                                                                |
| Home Assistant cannot connect to the character         | Run `docker compose logs seneschal`. If it "refused a connection from an unlisted address", add Home Assistant's address on **Connection**. When both run on one computer, the address may be that of Docker's network, such as `172.18.0.1`                                            |
| Every request gets an answer in Home Assistant's words | In the character's assistant in Home Assistant, switch **Prefer handling commands locally** off                                                                                                                                                                                         |
| Only some requests, such as playing an album, do       | An automation in Home Assistant with sentences of its own is answering them before the character is asked. Music Assistant's voice blueprint makes one. Switch that automation off under **Settings > Automations & scenes**. Anything only that automation could do then stops working |
| The character does not control something               | Expose it to Assist in Home Assistant                                                                                                                                                                                                                                                   |
| Speech is not understood, or there is no voice         | On **Speech**, press **Check** on each server, then **Test** to see what a speech-to-text server hears. If it hears the test but not you, turn on **Debug capture** on **Request history** for a while: it keeps each request's audio and text, so you can compare them                 |
| Signing in says the request came from another site     | Your reverse proxy changes the `Host` header, or its scheme for Seneschal is not `https`. See [Open it by a name](#open-it-by-a-name)                                                                                                                                                   |
| The browser cannot open the page                       | Use `https`, and check that `docker compose ps` lists `seneschal` as healthy                                                                                                                                                                                                            |

## Before the first release

With `git` installed, get the repository and build the images from it. This takes the place of
step 1 of [Start Seneschal](#2-start-seneschal); the folder is `packaging`.

```sh
git clone https://github.com/Chris-McQuiggan/Seneschal.git
cd Seneschal/packaging
```

The first `docker compose up` builds the images, which takes a while. To update, run `git pull`,
then the same `up` command with `--build` added.
