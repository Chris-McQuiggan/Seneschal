# ADR-024: Character folders, archives and their schema version

## Status

Accepted

Date: 2026-12-17; accepted 2026-12-17

## Context

A character is a folder in the data directory (design 5.1): `character.json` and its response
packs now, with a portrait and later a full avatar (a VRM model with its expression and gesture
maps, [ADR-010](ADR-010-avatar-vrm-and-performances.md)) to come. Administrators export a
character as one file and import it elsewhere, so the export must hold large binary files as well
as JSON. [ADR-019](ADR-019-api-versioning.md) point 9 asked settings exports, packs and character
archives each to carry a `version` key. A version inside every pack would say nothing the
character does not already say, and a version next to a character's content is easily mistaken
for a revision of that content. Shared characters also need credit for their author and the terms
they are shared under.

## Decision

1. **One layout for the folder and the archive.** A character's folder (`characters/<id>/`) and its
   archive hold the same files: `meta.json`, `character.json`, `lore.md`, an optional `LICENCE`, and
   `packs/<locale>.json`; the portrait and avatar files will join them. `lore.md` was added by
   [ADR-025](ADR-025-worlds.md), moving the lore out of `character.json`. The archive leaves out the
   character's port, which belongs to the install, and the files Seneschal makes for itself in the
   folder, such as the fallback phrase's cached audio (`fallback.wav`, `fallback.json`). An archive
   is a zip file (`<id>.seneschal.zip`), because a zip holds binary files and compresses them.
2. **`meta.json`** holds `schema_version`, an integer that says how the folder's files are laid
   out and read, never what they say, and three optional credits: `author`, `url` (an http or
   https address) and `version`, the character's own revision as its author numbers it. It names
   no paths: the schema version fixes where every file is. It has no `format` key: each import
   accepts one kind of archive, and an archive without `character.json` is refused as not a
   character. Unknown keys are refused, so a key this Seneschal does not know means the archive
   needs a newer schema version.
3. **Versions.** A folder or archive without `meta.json` has schema version 1. An older schema
   version is migrated as it is read, on start and on import; a newer one is refused, saying that
   it needs a newer Seneschal. A change to the layout or to how a file is read raises the schema
   version.
4. **Packs carry no version.** They are read as part of their character's folder, at its schema
   version. A pack pasted into the panel or found in an archive is checked against the current
   format and, if it would not load, refused with each problem named.
5. **`LICENCE`** is plain text, the terms the character is shared under, edited in the panel
   beside the credits. Seneschal neither reads nor enforces it.
6. **ADR-019 point 9** is amended: character folders and archives carry one `schema_version`, in
   `meta.json`; packs carry none of their own. Settings exports keep their own version, decided
   with backups.

## Consequences

### Benefits

- Export zips the folder and import unpacks it, so the two cannot drift apart.
- One number covers a character's files; nothing in a pack has to be kept in step.
- `schema_version` and the character's own `version` cannot be confused.
- Large avatar files fit an archive without encoding.

### Costs

- An archive is not readable without unzipping it, unlike a single JSON file.
- Import has to guard against hostile zips: it reads only the files the layout names, within size
  limits on each file and in all. Avatar files will need limits of their own.

## Alternatives Considered

### One JSON file holding the character and its packs

Readable and simple to check, but binary avatar files would have to be base64-encoded, a third
larger, in a file that grows with every model.

### A version in every pack

Packs are not used apart from their character, so a version in each would say nothing more, and
could disagree with the character's.

### An `archive.json` with a format name and version

Found only in archives, not in the folder on disk, so the folder's own layout had no version.
`meta.json` serves both.
