# ADR-027: Two-step sign-in for administrators

## Status

Proposed

Date: 2026-12-25

## Context

[ADR-012](ADR-012-security-model.md) allows an optional time-based one-time code (TOTP) for
administrators from v2. [ADR-023](ADR-023-admin-access.md) says how administrators sign in. A
second step must not lock the only administrator out: phones are lost, and the key file that opens
Seneschal's secrets can be too.

## Decision

1. **Optional, for each account.** An administrator turns it on for their own account, with their
   password and a first code from the app. Until that code is right nothing changes. Turning it on
   ends the account's other sessions.
2. **The codes** follow RFC 6238 with SHA-1, six digits and 30 seconds, which every authenticator
   app supports. The step before and the step after are accepted too, for clocks that disagree.
   Each code works once.
3. **The secret** is 160 random bits, encrypted at rest with the data key (ADR-023 point 7), with
   the account's ID as associated data. It is shown only while the app is being added, as a QR code
   and as text.
4. **Recovery codes.** Ten random codes of 80 bits, shown once, stored hashed (SHA-256), each good
   for one sign-in. They need no data key, so they work while secrets are locked. The administrator
   can replace them, with their password.
5. **Signing in.** The code is asked for only after the password is right. An attempt that stops
   there counts towards the limit of ADR-023 point 2, as a wrong code does; only a finished sign-in
   clears the count. Otherwise someone who knows the password could clear it between guesses.
6. **Turning it off** needs the password of the administrator who asks. Any administrator can turn
   it off for another, who has lost both phone and recovery codes: administrators can already
   delete and create each other's accounts.
7. **Audit.** Turning it on or off, new recovery codes, each recovery code used, and each wrong code
   after a right password are recorded, without the codes. A wrong code names the account, since
   whoever sent it knows its password.
8. **The QR code** is drawn by the panel's own encoder, tested against codes from another
   implementation. The secret goes to no other service.

## Consequences

### Benefits

- A stolen or guessed password is not enough to sign in.
- No new dependency, and nothing outside the house is involved.
- Losing the phone, the key file, or both leaves a way in.

### Costs

- A sole administrator who loses both phone and recovery codes cannot sign in, as with a forgotten
  password today.
- A code can be phished, unlike a passkey.
- Anyone who has the database and the key file can make codes.

## Alternatives Considered

### Passkeys (WebAuthn)

Stronger, but browsers allow them only on a domain name with a certificate they trust. Most
installs are reached by an IP address or with the self-signed certificate.

### Codes by email or a phone notification

These need another service, and Home Assistant's notifications would let whoever controls Home
Assistant sign in to Seneschal.

### Required for every administrator

Too much for a household install on a local network; ADR-012 makes it optional.

### A QR code library

Another runtime dependency to track, for one short text.
