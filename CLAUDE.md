# Claude Code Instructions

## Project status

[The status page](docs/status.md) says what is built and what is unverified. Each ADR's status
says whether it is accepted; a new ADR is `Proposed` until the maintainer accepts it.

## Commands

| Command                  | Purpose                                                                                   |
| ------------------------ | ----------------------------------------------------------------------------------------- |
| `uv sync --all-packages` | Install the pinned tooling and the workspace packages into `.venv`                        |
| `scripts/test.sh`        | ruff, pyright strict and pytest with the 90% coverage gate; must pass                     |
| `uv run rumdl fmt .`     | Format Markdown (tables aligned, list markers, spacing)                                   |
| `scripts/lint.sh`        | rumdl, SEN001, SEN002, SEN003 and yamllint; must pass (CI runs it on dev, master and PRs) |
| `uv run rumdl check .`   | Markdown structure and broken relative links only                                         |
| `pnpm check` in `admin/` | The panel's generated types, ESLint, Prettier, vue-tsc, Vitest and licences; must pass    |

After editing any Markdown, JSON or YAML file, run `uv run rumdl fmt .` and then `scripts/lint.sh`,
and fix any findings before reporting the work as done. rumdl is configured in
[pyproject.toml](pyproject.toml). The project rule SEN001
([scripts/check_list_continuation.py](scripts/check_list_continuation.py)) rejects an unindented
line directly after a list item, which Markdown would otherwise absorb into that item. SEN002
([scripts/check_json.py](scripts/check_json.py)) requires strict JSON with no duplicate keys. SEN003
([scripts/check_licences.py](scripts/check_licences.py)) checks the dependency register: every
direct runtime dependency approved, and every package Seneschal ships under a licence its
`ALLOWED` list permits. When
adding text after a list, leave a blank line before it. After editing Python, run `scripts/test.sh`.
After editing the panel or the Admin API's models, regenerate the panel's types
([admin/README.md](admin/README.md)) and run `pnpm check` in `admin/`. Never add a root
`package.json`: the repository is Python, and only the admin panel (`admin/`) has Node tooling of
its own.

## Where things live

| Need                                                                                                  | Read                                                                       |
| ----------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------- |
| Requirements, architecture, glossary, roadmap, questions                                              | [docs/seneschal.md](docs/seneschal.md) (canonical)                         |
| Why a decision was made                                                                               | [docs/adr/](docs/adr/)                                                     |
| Hosts, runtimes and external services                                                                 | [docs/environment.md](docs/environment.md)                                 |
| Runtime dependencies and licences                                                                     | [docs/dependencies.json](docs/dependencies.json)                           |
| Module-specific behaviour                                                                             | `docs/modules/<module>.md`, from [the template](docs/templates/module.md)  |
| How Seneschal uses Home Assistant, the HA permissions, and the HA facts the design relies on          | [docs/integrations/home-assistant.md](docs/integrations/home-assistant.md) |
| What a display client needs, for whoever writes one                                                   | [protocol/surface/README.md](protocol/surface/README.md)                   |
| What is built and what is unverified                                                                  | [docs/status.md](docs/status.md)                                           |
| Installing, updating and troubleshooting, for the person who installs it                              | [docs/install.md](docs/install.md)                                         |
| Using Seneschal, for the household and its administrator; keep it in step with behaviour it describes | [docs/guide/](docs/guide/index.md)                                         |
| Checks on real hardware, and their results                                                            | [docs/qualification/](docs/qualification/README.md)                        |
| How a release is built, signed and checked                                                            | [docs/releasing.md](docs/releasing.md)                                     |

## Documentation authority

- [docs/seneschal.md](docs/seneschal.md) is the canonical specification. Accepted ADRs are
  binding until superseded. Do not resolve a conflict silently; update the documents.
- Contracts (Surface API, Admin API, module API) live as schemas beside the code
  that owns them, in `protocol/` or `server/seneschal/api/`, and are linked from the design.
  They are versioned as [ADR-019](docs/adr/ADR-019-api-versioning.md) describes.

## Architectural rules

These summarise binding parts of the design; the linked sections are authoritative.

- The core imports no ML library (no PyTorch, CTranslate2, ONNX Runtime, TensorFlow) and must run on
  a Raspberry Pi 4 (design 3.1, ADR-013). Anything that loads a model runs in a companion service or
  an upstream Wyoming server.
- Home Assistant reaches Seneschal only through its built-in Wyoming integration; there is no
  custom HA integration in v1 (ADR-001). Seneschal reaches HA through its WebSocket API as a
  non-admin user (design 9.1, [the HA document](docs/integrations/home-assistant.md)).
- Seneschal stores no timers: they live in Home Assistant's timer lists (ADR-008).
- Modules import only `seneschal.api` (design 4, ADR-003).
- Skills return outcomes with typed facts; only responders write words (ADR-005).
- Text sent to Home Assistant, TTS or a text surface never contains reply-markup cues (design 6.3).
- Room comes only from the requesting device's HA area or a room named in the request. Never
  read presence, tracking or camera entities to place a person (ADR-007).
- Neither a voice match nor a name the speaker says authorises anything (ADR-006, ADR-012).
- A display client's commands are invoked only through the Surface API, as the client declared
  them (ADR-009). Never drive a client (Skyhold or any other) through another interface, such as
  its MQTT topics. Seneschal holds no client-specific command IDs, layouts or sentences.
- Character endpoints speak Wyoming, which has no authentication: they accept connections only
  from the configured Home Assistant hosts (ADR-012).
- Every module fails soft to a named fallback and reports health (design 14).
- Types: pyright strict and Pydantic v2 at every boundary; dates and times with `whenever`;
  stored instants are epoch milliseconds (ADR-002).
- Never write secrets, tokens, voice recordings or embeddings to logs, fixtures, traces or docs.
  Exported telemetry also carries no transcripts, match scores or people's names or IDs, and no
  metric has a person label (ADR-022).
- No personal information and no specific deployment in docs, code, tests, fixtures or commit
  messages: no real names, addresses, hostnames, IP addresses, account names, device IDs or
  descriptions of anyone's home or hardware. Use placeholders (`example.com`, `.example`,
  192.0.2.0/24, 2001:db8::/32, invented names) and generic hardware classes ("a GPU host",
  "a Pi 5"). Examples of rooms and requests stay generic ("the kitchen", "set a timer")
  (ADR-012). Public information is fine (for example, links to the project's public
  repositories).
- Structured data in file formats Seneschal defines is plain JSON, never YAML or any format where
  whitespace carries meaning; prose, such as lore, is Markdown in a `.md` file of its own; formats
  other projects define keep theirs (ADR-014, ADR-025).
- Runtime dependencies, models and assets need an entry in the dependency register (ADR-015).

## Ask before

- Moving an ADR from `Proposed` to `Accepted`, or contradicting an accepted one.
- Adding a runtime dependency, a module kind, or a breaking change to any versioned API.
- Anything that stores, sends or keeps voice audio or embeddings beyond what design 13 allows.
- Widening the Home Assistant permissions Seneschal uses, or the default denied domains.
- Building v2 or vx scope.
- Implementing a module before its module document is approved. Draft it from
  [the template](docs/templates/module.md) with status "Draft, awaiting approval" first.
- Changes another repository must make, such as Skyhold's: they belong in its own documents and
  pull requests, not here.
- Anything in [the open questions](docs/seneschal.md#17-open-questions).

## Implementation approach

- Branch from `dev` and open pull requests against it; `master` only moves at a release, as
  [contributing](CONTRIBUTING.md#branches-and-merging) describes. Rebase onto `dev` before merging.
- Work against the roadmap and acceptance criteria in the design; keep the status page current.
- Record consequential decisions as ADRs (status `Proposed`) from [the
  template](docs/templates/adr.md).
- For external integrations (Home Assistant, Wyoming, ESPHome, Piper, the apps), check current
  official documentation before relying on an API.
- Hardware-dependent behaviour (satellites, audio, GPUs, the Pi 4 and Pi 5) cannot be verified
  from a development machine. Say so explicitly rather than claiming it works.
- Add or update tests for every behaviour change; report what was verified and what was not.
