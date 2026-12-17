# ADR-023: Admin access, the data key and the panel's stack

## Status

Accepted

Date: 2026-12-17; accepted 2026-12-17, with point 10 added at acceptance

## Context

The admin panel and the Admin API ([ADR-014](ADR-014-admin-panel-and-config.md)) need local
accounts with Argon2id hashes, sessions with CSRF protection and rate-limited sign-in, over TLS
with a self-signed certificate generated on first start ([ADR-012](ADR-012-security-model.md)).
Secrets are encrypted with a data key wrapped by a key kept outside the data directory. These
documents do not say how the first account is created on a fresh install, how sessions and CSRF
work, where the wrapping key comes from, or what becomes of the start-up settings read from the
environment before the panel existed. ADR-014 chose Vue 3 and Vite for the panel but no router or
components. Secrets and tokens never go to logs (ADR-012, ADR-022).

## Decision

1. **The first account.** While no admin account exists, the core writes a random single-use
   setup code (80 bits, shown as four groups of four characters) to `admin-setup-code` in the data
   directory, readable only by the core's user, and logs only the file's path and how to read it.
   The panel asks for the code before creating the first account. The code is stored hashed, is
   replaced at each start until an account exists, and stops working, with the file deleted, once
   the first account is created. Later accounts are created by a signed-in administrator.
2. **Passwords.** Argon2id with argon2-cffi's defaults (RFC 9106 low-memory profile); at least 12
   characters, no other composition rules. Sign-in failures are limited per client address and per
   account name: after 5 failures, each further attempt waits twice as long as the last, up to 15
   minutes. Every sign-in, failure, sign-out and account change goes to the audit log, without the
   password.
3. **Sessions.** A random 256-bit session ID in a cookie that is `HttpOnly`, `Secure` and
   `SameSite=Strict`, stored hashed (SHA-256) in the database. A session ends after 12 hours unused
   or 7 days in all, at sign-out, or when its account's password changes.
4. **CSRF.** Each session has its own random CSRF token, which the panel reads from the session
   endpoint and sends in an `X-CSRF-Token` header on every request that changes something. The core
   also rejects such requests whose `Origin` header is present and is not the core's own.
5. **The Admin API** lives under `/api/admin/`. It is private to the bundled panel and not
   versioned ([ADR-019](ADR-019-api-versioning.md)). Requests and replies are Pydantic models;
   errors are `{"error": {"code": ..., "message": ...}}` with a matching HTTP status.
6. **TLS.** The panel, the Admin API and `/healthz` share one HTTPS port (8765 by default). On first
   start, unless a certificate and key are configured, the core generates an ECDSA P-256
   certificate valid for 10 years, for its host name, `localhost` and the addresses it finds, and
   keeps it in `tls/` in the data directory. The container's health check does not verify it.
7. **The data key.** A 256-bit data key encrypts each secret with AES-256-GCM, with the secret's
   name as associated data. The data key is stored in the database, wrapped (AES-256-GCM) by a
   256-bit key read from a file outside the data directory (`SENESCHAL_KEY_FILE`, by default
   `/keys/seneschal.key`). If that file is missing and its directory is writable, the core creates
   it on first start; the compose file mounts a volume of its own there, which may be replaced by a
   container secret. Without the key the core starts, says why in the health summary and the panel,
   and leaves secrets locked; it never makes a new data key over an existing one.
8. **Settings from the environment.** Settings that the panel owns (Home Assistant's address and
   token, the allowed hosts, announcement and speech servers) are read from the environment only
   to seed an empty database on first start. After that the panel and the Admin API are their only
   writers; the core logs a notice when such a variable is set but no longer used. The start-up
   options of ADR-014 (data directory, panel address and port, key file, certificate) stay in the
   environment.
9. **The panel's stack**, alongside Vue 3, vue-i18n and Vite: TypeScript, vue-router and
   Vuetify, with Vuetify's Vite plugin importing only the components used; Vitest with happy-dom
   and Vue Test Utils, vue-tsc, ESLint and Prettier; pnpm. The tool versions follow Skyhold's admin
   remote. Pages whose components Vuetify does not provide (pack preview, avatar and portrait) use
   Seneschal's own components beside it.
10. **Password managers.** Every form that takes a password works with browsers' and password
    managers' saving, filling and generating. Fields carry the standard `autocomplete` tokens:
    `username` for the name of the account signing in or being changed, `current-password` at
    sign-in and as the current password, `new-password` for a password being set. Adding another
    administrator's account leaves the name unmarked, so a manager does not save that account as
    the signed-in administrator's own. Each field also has a `name`. A form that changes a
    password also shows the account's name with `username`, so the manager updates the right
    entry. New-password fields declare the minimum length as `passwordrules`, for generators that
    read it. Pasting is never blocked, and passwords up to 4096 characters are accepted.
    `/.well-known/change-password` redirects to the panel's password change ([the W3C
    draft](https://w3c.github.io/webappsec-change-password-url/)). The setup code is not a
    password and is marked `autocomplete="off"`.

## Consequences

### Benefits

- Nobody else on the LAN can claim a fresh install, and no secret reaches a log.
- One writer for settings, as ADR-014 intends, with a working install straight from the
  environment.
- The wrapping key can be kept out of backups of the data volume.
- Password managers save, fill, generate and update administrators' passwords, and can open the
  password change directly.
- Forms, tables and dialogs come from Vuetify, so the panel's own code goes on the pages that need
  it.

### Costs

- The administrator reads the setup code from inside the container once.
- Browsers warn about the self-signed certificate until the administrator trusts it or configures
  one of their own.
- Losing the key file loses the secrets and voice data; the panel says so where the key is shown.
- Vuetify is a large runtime dependency with a Material look, themed to Seneschal's own.
- Changing an environment variable after first start does nothing, which may surprise; the
  notice says so.

## Alternatives Considered

### The setup code in the log

Easiest to find with `docker logs`, but it is a secret in a log until used, which ADR-012 and
ADR-022 forbid.

### The first account from environment variables or a command

The password would sit in the compose file or `.env`, or every install would need a shell inside
the container.

### The first visitor creates the account

Anyone on the LAN could claim the install before the administrator.

### Nuxt

Server rendering, server routes and file-based routing go unused when the Python core serves a
static app, for many more dependencies and a second build system.

### No component library

Matches Skyhold's admin remote, but the panel is mostly forms and tables, which Vuetify provides
accessibly and tree-shaken.

### Environment variables that always override the database

Two writers for one setting, which ADR-014 rejects.
