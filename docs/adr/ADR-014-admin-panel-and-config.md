# ADR-014: Admin panel and configuration

## Status

Accepted

Date: 2026-12-13; accepted 2026-12-16

## Context

Admin is king: everything configurable, with sensible defaults. Skyhold's admin remote is built
with Vue 3 and Vite. The core runs on a Pi 4 or larger, in a container in v1 and also as a Home
Assistant app from v2, where Home Assistant can show an app's own web interface in its sidebar
(ingress). The panel must be able to change settings (design 18, criterion 9), and a file that
the administrator also edits by hand would give settings two writers.

## Decision

1. **Admin panel**: a Vue 3 + Vite single-page app with vue-i18n (en-GB default), built at
   release time and served as static files by the core. It uses only the Admin API.
2. **Pages**:
   - **Setup**: a wizard for the HA connection, finding Wyoming speech-to-text and text-to-speech
     servers on the LAN, choosing a profile, and **Set up in Home Assistant**.
   - **Characters**: identity, lore, voice (from the voices the TTS servers offer), packs with
     preview, portrait and avatar files, permissions, import and export.
   - **Devices**: satellites with their rooms, wake words and characters, paired display clients,
     surfaces, room overrides.
   - **People**: enrol, re-enrol, thresholds, delete and export data.
   - **Wake words**: in v1, the wake words available on each satellite, assigned on **Devices**;
     importing, recording, training jobs and reports, approval and delivery come in v2.
   - **Display clients**: pairing, declared commands and their sentences, health.
   - **Modules**: install state, settings forms from schemas, health, fallbacks, declared hosts.
   - **Speech**: upstream speech-to-text and text-to-speech servers in order, with their health
     and the voices each offers; the speaker ID service's health.
   - **General**: locale, units, HA connection, endpoint ports and allowed HA hosts.
   - **Monitoring**: monitoring tokens, the Prometheus endpoint and OTLP export, all off by
     default ([ADR-022](ADR-022-observability.md)).
   - **Health**, **Traces**, **Audit log**, **Backup and restore** (voice data excluded unless
     included for that backup), **Settings export and import**, **Updates**.

   *Amended 2026-12-31:* the pages are grouped by what someone comes to do, and named in plain words.
   What each can do is unchanged.

   - **Home**: Overview (was Health, with Updates), Setup, Rooms and satellites (was Devices), Displays
     (was Display clients).
   - **Household**: People, Phrases, Messages and help, Music.
   - **Voice**: Characters, World, Speech (with the speaker ID service and its pairings), Skills (was
     Modules).
   - **System**: Connection (Home Assistant, the character endpoints, the certificate and monitoring),
     Backup (with settings export and import), Privacy (how long things are kept), Accounts, Feedback,
     Request history (was Traces), Audit log.

   The Overview shows only what needs attention, and folds the rest away.
3. **Settings live in the database**, validated by Pydantic models, and change only through the
   panel and the Admin API, each change in the audit log. They can be exported as JSON with a
   `version` key and no secrets, to review, keep in version control or copy to another install,
   and imported again. An import is validated as a whole, migrated from older versions, shown as
   a difference, and applied only when the administrator confirms; an invalid import changes
   nothing.

   **File formats.** Every file format Seneschal defines (the settings export,
   `character.json`, response packs, and any later one) is plain JSON (RFC 8259), with no meaning
   in whitespace or indentation, read by the standard library and Pydantic with no extra
   dependency. A format another project defines (ESPHome packages, v2) is written in that
   project's format. Clarified by [ADR-025](ADR-025-worlds.md): the rule covers
   structured data; prose, such as lore, is Markdown in a `.md` file of its own.

4. **Start-up options** needed before the panel can run (the data directory, the panel's address
   and port, the location of the key that wraps the data key) come from environment variables or
   command-line flags or a small config file.
5. **Secrets** (tokens, API keys) are stored encrypted in the database with the data key
   ([ADR-017](ADR-017-storage.md)). Settings refer to them by name, and exports leave them out.
6. **Defaults**: a fresh install with only HA's address and a token gives a working default
   character on the `all-local` profile with HA delegation, once its pipeline is set up.
7. Recording in the browser needs a secure context, which the core's TLS (or HA's ingress)
   provides.
8. **As a Home Assistant app (v2)**, the panel is also offered through HA's ingress, available
   only to HA administrators; Seneschal's own accounts still work on its own address.

## Consequences

### Benefits

- One place to manage everything, and one writer for settings: no hand edits to merge, no
  comments to keep, no reload of a file that may be half written.
- Settings stay readable and diffable through JSON exports.
- Same stack as Skyhold's admin remote.

### Costs

- A second Vue app to maintain.
- Settings cannot be changed with a text editor on the host; a change made outside the panel goes
  through an import.
- Ingress (v2) adds a second way in to the panel, which the security model must cover.

## Alternatives Considered

### A hand-edited `config.yaml` that the panel also rewrites

Readable and diffable in place, but with two writers: the panel must keep comments and formatting
(a ruamel.yaml round-trip), merge hand edits made while it runs and reload safely, and secrets
need a separate store.

### YAML for Seneschal's own file formats

Familiar to Home Assistant users and pleasant for prose such as response packs, but indentation
carries meaning, so a misplaced space silently changes structure, and implicit typing turns some
strings into numbers or booleans. JSON makes structure explicit.

### JSON5 or JSONC for Seneschal's own file formats

Both add comments and trailing commas to JSON, which helps hand-written files such as response
packs, but each needs a parser dependency, and editors check JSON5 against a JSON Schema less
well than JSON. Comments are not needed in v1, since the admin panel edits packs and settings.
Either can be adopted later without breaking existing files, because plain JSON is valid in both.

### Home Assistant's config flow as the admin UI

Too limited for recording, pack editing and avatars, needs a custom integration, and would tie
Seneschal's admin to HA.
