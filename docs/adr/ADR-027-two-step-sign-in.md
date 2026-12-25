# ADR-027: Two-step sign-in and passkeys for administrators

## Status

Accepted

Date: 2026-12-25; accepted 2026-12-27

## Context

[ADR-012](ADR-012-security-model.md) allows an optional time-based one-time code (TOTP) for
administrators from v2. [ADR-023](ADR-023-admin-access.md) says how administrators sign in. A
second step must not lock the only administrator out: phones are lost, and the key file that opens
Seneschal's secrets can be too.

Passkeys (WebAuthn) are stronger than a password and a code: they cannot be guessed, reused or
phished. Browsers allow them only on a host name, over HTTPS with a certificate they trust. Most
installs are first opened by an IP address with the self-signed certificate, but some are behind a
reverse proxy, such as Nginx Proxy Manager, that gives them a name and a trusted certificate.

## Decision

Two-step sign-in:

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
   clears the count. Otherwise someone who knows the password could clear it between guesses. The
   code has a form of its own, so that password managers recognise its field and can fill it in.
6. **Turning it off** needs the password of the administrator who asks. Any administrator can turn
   it off for another, who has lost both phone and recovery codes: administrators can already
   delete and create each other's accounts.
7. **Audit.** Turning it on or off, new recovery codes, each recovery code used, and each wrong code
   after a right password are recorded, without the codes. A wrong code names the account, since
   whoever sent it knows its password.
8. **The QR code** is drawn by the panel's own encoder, tested against codes from another
   implementation. The secret goes to no other service.

Passkeys:

9. **Offered where they can work.** The Accounts page offers to add one when the panel is opened by
   a host name over HTTPS, and the sign-in page offers to use one when there is one for that host
   name. At an IP address neither appears. The browser itself refuses an untrusted certificate, and
   the panel says so.
10. **A passkey signs in alone,** without the password or a code. It must be discoverable and
    confirm the person, by fingerprint, face or PIN (user verification `required`), so it is
    something they have and something they know or are.
11. **The password always still works,** with a code when two-step sign-in is on. Passkeys are bound
    to the host name they were made on, so changing it, or going back to the IP address, must not
    lock anyone out.
12. **Adding and removing** needs the administrator's password. Each passkey has a name they give
    it; an account can have 20. Turning two-step sign-in on or off, or changing the password, leaves
    passkeys as they are.
13. **What is kept** is the credential's ID and public key, its name and host name, and when it was
    made and last used. None of it can sign in. No attestation is asked for, and signature counters
    are not checked, since synchronised passkeys have none.
14. **Checking.** The origin must be exactly the one the panel was opened by, taken from the request's
    `Host`, which a reverse proxy must pass on. Each challenge is random, works once, for one purpose
    and for five minutes, and is kept in memory.
15. **Limits.** Failed passkey sign-ins are slowed by client address, counted apart from passwords:
    someone guessing passwords does not keep a passkey out, and a passkey does not clear their count.
16. **Audit.** Adding, removing, signing in with, and failing to sign in with a passkey are recorded.
17. **The `fido2` library** (Yubico) checks what browsers send. It needs only `cryptography`, which
    the core has already.

## Consequences

### Benefits

- A stolen or guessed password is not enough to sign in.
- A passkey cannot be phished, and is quicker than a password.
- Nothing outside the house is involved.
- Losing the phone, the key file, or both leaves a way in.

### Costs

- A sole administrator who loses both phone and recovery codes cannot sign in, as with a forgotten
  password today.
- A code can be phished, unlike a passkey. Since the password still works, an account with passkeys
  is as strong as its password, and its code if it has one.
- Someone who knew the password could have added a passkey, and changing the password does not remove
  it. The Accounts page lists them.
- One more runtime dependency, which holds an Apache-2.0 part and Mozilla's public suffix list
  (MPL-2.0) as well as its own BSD-2-Clause code.
- Behind a reverse proxy every client has the proxy's address, so failed sign-ins by one slow all.
- Anyone who has the database and the key file can make codes.

## Alternatives Considered

### Passkeys only

They do not work at an IP address or with the self-signed certificate, which is how most installs
are opened.

### A passkey as a second step after the password

Safer only against someone who has both the device and its PIN, and slower every time.

### Another library, or none

`webauthn` (py_webauthn) does the same and brings four more packages. Checks as delicate as these are
better not written here.

### Trusting a proxy's `X-Forwarded-For`

It would tell clients apart behind a proxy, but needs a setting for which proxies to trust: set
wrongly, anyone could name an address and escape the limit.

### Codes by email or a phone notification

These need another service, and Home Assistant's notifications would let whoever controls Home
Assistant sign in to Seneschal.

### Required for every administrator

Too much for a household install on a local network; ADR-012 makes it optional.

### A QR code library

Another runtime dependency to track, for one short text.
