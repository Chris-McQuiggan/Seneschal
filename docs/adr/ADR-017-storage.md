# ADR-017: Storage in SQLite

## Status

Accepted

Date: 2026-12-13; accepted 2026-12-16

## Context

The core keeps state that must survive a restart: settings and secrets
([ADR-014](ADR-014-admin-panel-and-config.md)), people and their voice profiles, enrolment
recordings (and wake-word recordings from v2), pairing tokens, admin accounts and sessions, the
audit log, request traces, match scores, training jobs and wake-word model records. Some of it is
biometric or secret and must be encrypted; some must be pruned on a schedule (design 13). It must
not be corrupted by a power cut, which is likely on a Pi. Skyhold settled the same question with
SQLite behind a store interface (its ADR-009). The core must stay light on a Pi 4, with few
dependencies.

## Decision

1. **One SQLite database**, `seneschal.db` in the data directory, through Python's standard
   `sqlite3` module, behind typed repository interfaces in the core. Calls run on one dedicated
   writer thread with an async interface, so the event loop never blocks.
2. **Durability.** `journal_mode=WAL`, `synchronous=FULL`, one transaction per logical change.
3. **Typed rows.** Every row is validated through a Pydantic model on write and read. Instants are
   epoch milliseconds ([ADR-002](ADR-002-python-strictly-typed.md)).
4. **Encryption.** Biometric columns (recordings, voice profiles) and secrets are encrypted per
   record with the data key ([ADR-012](ADR-012-security-model.md)); the rest is plain.
5. **Migrations.** Ordered SQL migrations tracked with `PRAGMA user_version`, run in a transaction
   at start after a snapshot. A database from a newer version than the core is opened read-only
   with a health notice, never overwritten.
6. **Recovery.** `PRAGMA quick_check` at start. On failure, the damaged file is kept as
   `seneschal.db.corrupt-<timestamp>`, the latest snapshot is restored, and a notice is raised.
7. **Snapshots and backups.** A daily snapshot through SQLite's online backup API, the last 7
   kept. A user backup is an archive of a snapshot (settings and state), the characters and the
   wake-word models, with secrets re-encrypted under a backup passphrase. Voice data is left out
   unless the administrator includes it for that backup; then it is encrypted under the same
   passphrase. Restore validates and migrates, and keeps a safety copy that can be undone.
8. **Retention** runs hourly and deletes what has outlived the retention in design 13.
9. **Files** stay files: each character's directory (`characters/<id>/`) and approved wake-word
   models (`wakewords/<id>/<version>/`). The utterance ledger, and the speech cache (vx), are
   memory only.

## Consequences

### Benefits

- A mature, transactional engine with no extra dependency.
- The same pattern as Skyhold, so the two projects behave alike for administrators.
- Backups that cannot leak biometrics by default.

### Costs

- Hand-written SQL and migrations, with tests for each.
- The database is less inspectable than plain files; the panel and an export command cover support.

## Alternatives Considered

### SQLAlchemy with Alembic

Typed queries and generated migrations, but two more dependencies and more memory for a small,
simple schema.

### JSON files with atomic writes

No dependency, but atomicity, fsync ordering and recovery would be in-house code needing
fault-injection tests.

### PostgreSQL

A second service to run, for a single household's small data.
