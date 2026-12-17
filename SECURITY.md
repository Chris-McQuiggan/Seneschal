# Security policy

## Supported versions

Seneschal has no release yet. Once it does, only the latest release receives security fixes.

## Reporting a vulnerability

Report vulnerabilities privately through GitHub:
[Report a vulnerability](https://github.com/Chris-McQuiggan/Seneschal/security/advisories/new)
(the **Security** tab, then **Report a vulnerability**). Do not open a public issue, discussion
or pull request for a security problem.

Include what you can of:

- the Seneschal version, its deployment profile and how it is installed;
- the component involved, such as the admin panel, an API, a worker, the Home Assistant
  integration or a module;
- steps to reproduce, and what an attacker gains.

Do not include real credentials, access tokens, voice recordings or private Home Assistant
configuration in a report. Use placeholders.

Seneschal is maintained by one person in their spare time, so there is no set response time. A
confirmed problem may be fixed in a release and published as a GitHub security advisory, which can
credit you if you wish.

## Scope

Seneschal is designed to run on a home network, but does not trust it. In scope:

- the admin panel, its accounts, sessions and API;
- the Surface API, client pairing, tokens and certificate pinning, and the speaker ID worker's
  local socket;
- the Wyoming endpoints and their host allow-list;
- the Home Assistant user's permissions, the direct tools' domain limits and denied domains;
- voice data: enrolment recordings, speaker embeddings, debug capture, their encryption and
  retention, and their handling by the trainer worker;
- anything that would let a voice match authorise an action;
- secrets, their encryption in the database, settings exports and backups;
- the container image, the Home Assistant app and the trainer image (both v2), and releases.

Out of scope are vulnerabilities in the services Seneschal connects to (Home Assistant, ESPHome,
Skyhold, Mealie and others), which belong with those projects, and the limits of voice matching
itself: it is not authentication, and the design says so.
