# Contributing

## Before you start

- Read the [design](docs/seneschal.md) and the [agent instructions](CLAUDE.md), which also hold
  the project's working rules for people.
- The design owns product and architecture requirements. Supporting documents add detail; accepted
  ADRs record rationale.
- Everyone taking part follows the [code of conduct](CODE_OF_CONDUCT.md). Report security problems
  privately as [the security policy](SECURITY.md) describes, never in a public issue.
- If a requirement is unresolved or conflicts with an accepted decision, raise it rather than
  silently choosing a direction.

## Changes

- What Seneschal includes is the maintainer's decision. A request or contribution may be declined
  without a reason.
- Add or update focused tests for changed behaviour.
- Update the document that owns a detail and link to it from others instead of copying it. Docs
  describe the current behaviour; record the reason for a decision in its ADR, not as history in
  the docs.
- Record consequential architecture decisions in an ADR from [the template](docs/templates/adr.md),
  marked `Proposed` until the maintainer accepts it. Describe a new module from
  [the module template](docs/templates/module.md) and have it approved before building it.
- New runtime dependencies, models and assets need an approved entry in [the register](docs/dependencies.json).
  The register exists to check at a glance that everything Seneschal ships is under a licence
  compatible with its own, and to see what a change of licence would affect. Each entry has
  `name`, `licence` (an SPDX expression where one exists, and nothing else), `purpose`,
  `replacement` and `status` (`proposed` or `approved`). Models add `training_data_licence`.
  `notes` holds anything else about the licence. `"optional": true` marks what Seneschal does
  not ship: models and voices downloaded on first use or used only in CI, and the separate servers
  an installer sets up. Everything else ships. SEN003 (`scripts/check_licences.py`, run by
  `scripts/lint.sh` and `pnpm check`) fails on a direct dependency without an approved entry, and
  on any shipped entry or any package installed with them whose licence is not in its `ALLOWED`
  list; `--report` prints every package's licence.

## Branches and merging

- `dev` is the default branch. Branch from it and open pull requests against it.
- `master` holds releases only. A release fast-forwards `master` to a commit on `dev` and tags it,
  so the two branches share one history; it never goes through a merge button.
  [Releasing](docs/releasing.md) has the steps.
- Both branches take changes only through pull requests that pass CI, and keep a linear history.
- Rebase a branch onto its target before merging; a pull request must be up to date to merge.
- A pull request that does one thing is squash-merged. A larger one is tidied into commits that
  each stand on their own (each passes the checks, and reverting one breaks nothing outside it),
  then rebase-merged.

## Privacy in the repository

Seneschal runs in people's homes. Docs, code, tests, fixtures, examples and commit messages contain
no personal information and no specific deployment: no real names, addresses, hostnames, IP
addresses, account names, device IDs or descriptions of anyone's home or hardware. Use
placeholders (`example.com`, `.example`, 192.0.2.0/24, 2001:db8::/32, invented names) and generic
hardware classes ("a GPU host", "a Pi 5"). Public information is fine (for example, links to the
project's public repositories).

Never commit credentials, access tokens, voice recordings, speaker embeddings or private Home
Assistant configuration.

## Licence

Seneschal is licensed under the [GNU Affero General Public License v3.0 or later](LICENSE). By
submitting a contribution you agree to license it under that licence.

## Formatting

Follow [`.editorconfig`](.editorconfig) for indentation and line endings. Tooling is Python, managed
with [uv](https://docs.astral.sh/uv/): run `uv sync --all-packages` once, then `uv run rumdl fmt .`
to format Markdown and `scripts/lint.sh` before committing. [rumdl](https://rumdl.dev/) checks and
formats Markdown, [`scripts/check_list_continuation.py`](scripts/check_list_continuation.py)
(SEN001) rejects an unindented line directly after a list item,
[`scripts/check_json.py`](scripts/check_json.py) (SEN002) requires strict JSON with no duplicate
keys, and yamllint checks the YAML that GitHub requires. In VS Code, the recommended extensions
format Markdown on save and show findings as you type. After changing Python, run `scripts/test.sh`:
ruff, pyright (strict) and pytest with a 90% coverage gate.

After changing how the core works with Home Assistant, run `scripts/ha_test.sh` as well. It needs
Docker on Linux, starts a throwaway Home Assistant and tests the core against it, as CI does.

The satellite's setup changes the machine it runs on, so its test, `scripts/satellite_test.sh`, runs only
in CI.
