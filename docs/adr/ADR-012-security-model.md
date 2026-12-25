# ADR-012: Security model

## Status

Accepted

Date: 2026-12-13; accepted 2026-12-16; point 12 amended on 2026-12-20: the secret scanner runs
in CI; point 5 amended on 2026-12-25: one list of patterns replaces the allowlist and the deny list

## Context

The assistant hears the household, controls the house, holds voice biometrics and will be
published as open source. It must be secure by default with no expertise from the admin. Home
Assistant reaches it over Wyoming, which has no authentication
([ADR-001](ADR-001-home-assistant-assist-backbone.md)), and a character endpoint acts on the text
it is given. Home Assistant does not restrict a non-admin user to some entities: such a user can
call any action on any entity.

## Decision

1. **Authenticate everything that can be.** The Admin and Surface APIs need credentials and run over
   TLS. A self-signed certificate is generated on first start unless one is configured; clients pin
   it at pairing. Companion services (speaker ID; the trainer from v2) connect to the core over TLS
   with their own pairing tokens and pin its certificate, so request audio and embeddings cross the
   network only encrypted. A companion service on the core's host is paired through a volume only
   the two containers share.
2. **Fence what cannot.** Character endpoints (Wyoming) bind to a configured address and accept
   connections only from the configured Home Assistant hosts, refusing and logging any other. As a
   Home Assistant app (v2) they listen only on the internal network HA uses to reach apps. The
   upstream speech connections carry only audio and reply text, and are the administrator's LAN
   choice.
3. **Admin accounts.** Argon2id password hashes, session cookies (`Secure`, `HttpOnly`,
   `SameSite=Strict`), CSRF tokens, rate-limited sign-in, an audit log of every change, and
   optional TOTP from v2.
4. **Paired clients.** Each display client and companion service (speaker ID; the trainer from v2),
   and each monitoring consumer of `/metrics` and `/api/health`
   ([ADR-022](ADR-022-observability.md)), gets its own token, shown once, stored hashed, scoped to
   one API, revocable.
5. **Least privilege in HA.** A dedicated non-admin HA user. Because HA does not limit such a user
   to some entities, Seneschal limits itself: delegated requests go through HA's Assist exposure;
   direct HA tools control only what the administrator's **list of patterns** allows. (Amended
   2026-12-25. The first version had an allowlist, empty by default, and a separate deny list.)
   A pattern is an entity ID in which `*` stands for any text; one that starts with `!` denies,
   and always wins. What no pattern allows is denied, so an empty list denies everything. The
   default is `*`, `!lock.*`, `!alarm_control_panel.*`, `!cover.*`, `!valve.*` and `!script.*` (a
   script may do any of the others): a starting point the administrator can change either way, up
   to `*` alone. The panel warns while the list
   allows a domain the default denies. A room, floor, label, device or `group.*` entity is
   resolved to its entities first, and those denied are left out. Steps that need an HA
   administrator use a one-time sign-in whose token is revoked and discarded
   ([ADR-004](ADR-004-characters-as-pipelines.md)). As a Home Assistant app (v2), Seneschal does
   not use the Supervisor's Home Assistant API access (`homeassistant_api`), which acts as an
   administrator; it uses the same non-admin user.
6. **No authorisation by voice** ([ADR-006](ADR-006-speaker-identification.md)).
7. **Biometric data.** Enrolment audio, wake-word recordings (v2) and voice profiles are
   encrypted at rest with a data key wrapped by a key kept outside the data directory: a
   container secret or a file mounted outside the data volume or, as a Home Assistant app (v2),
   the app's private storage, left out of HA's backups. They stay in the core, can be exported
   and deleted per person, and are kept only while the person is enrolled. The speaker ID service
   and the upstream STT process request audio without keeping it; enrolment audio goes to the
   speaker ID service to be embedded, and embeddings go only to the core; the trainer (v2) deletes
   recordings when its job ends.
   Request audio is not stored unless debug capture is on (default 24 h, with a standing
   warning). Enrolling a child needs an adult admin's confirmation.
8. **Backups** leave voice data out unless the administrator includes it for that backup; secrets
   and any included voice data are encrypted under a backup passphrase
   ([ADR-017](ADR-017-storage.md)). Home Assistant's own backups of the app (v2) leave out voice
   data and the key that wraps the data key (`backup_exclude`).
9. **Secrets** are stored encrypted in the database with the data key; never in settings, settings
   exports, logs, traces or unencrypted backups.
10. **Local by default.** No module contacts the internet unless the admin enables one that
    declares it.
11. **Supply chain.** Locked, hashed dependencies; a dependency register, checked against a
    licence report generated from the lock file ([ADR-015](ADR-015-licence-and-dependencies.md));
    CI-built images; signed releases; a published security policy.
12. **No personal or deployment data in the repository.** Docs, code, fixtures, tests and examples
    use placeholders: `example.com` and `.example` hosts, documentation address ranges
    (192.0.2.0/24, 2001:db8::/32), invented names and generic hardware classes. Public
    information is fine, such as links to the project's public repositories. Test audio is
    synthesised, never recorded from people ([ADR-021](ADR-021-testing.md)). CI runs a
    secret scanner (gitleaks, over the whole history; amended 2026-12-20), and contributors may keep a local, untracked list
    of their own names, hosts and addresses for a pre-commit check.

## Consequences

### Benefits

- Safe on a home LAN without hardening by hand.
- Clear answers for anyone publishing or auditing it, including where HA's own permissions stop.

### Costs

- Pairing steps for each client.
- Self-signed TLS needs pinning in every client.
- An address allow-list is weaker than authentication: anything that can take over the HA host's
  address can talk to a character endpoint. A custom Home Assistant integration (v2) could replace
  it.

## Alternatives Considered

### Trusting the LAN

Every other device on a home network, smart TVs included, could then drive the house.

### A stored HA administrator token

Simpler setup, but full control of Home Assistant held permanently for occasional steps.
