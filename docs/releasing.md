# Releasing

A release is built in CI from a version tag ([ADR-020](adr/ADR-020-packaging.md) point 6) by
[the release workflow](../.github/workflows/release.yml), which runs on GitHub Actions and on
Forgejo Actions alike. It is signed the way Skyhold signs its releases, with a key of
Seneschal's own.

## What a release holds

| Asset                 | What it is                                                                                          |
| --------------------- | --------------------------------------------------------------------------------------------------- |
| `*.whl`               | The Python wheels: the core (with the admin panel built in), the speaker ID service and their parts |
| `IMAGES`              | The core's and the speaker ID service's images, each named by its tag and digest                    |
| `compose.yaml`        | The compose file, with those images as its defaults                                                 |
| `env.example`         | The settings the compose file reads, to copy to `.env`                                              |
| `SHA256SUMS`          | The SHA-256 checksum of each file above                                                             |
| `SHA256SUMS.sig`      | An Ed25519 signature of `SHA256SUMS`                                                                |

Each image is published for amd64 and arm64 as `seneschal` and `seneschal-speaker-id`, tagged with
the version; `latest` moves only for a release that is not a pre-release. Because `IMAGES` names
each image by digest and is in the signed checksums, the signature covers the images too.

## Checking a release

`packaging/release-key.pub` in the repository is the public key, also at the tag's commit. With
the release's assets in one folder, either of these checks the signature and then every checksum:

```sh
openssl pkeyutl -verify -pubin -inkey release-key.pub -rawin -in SHA256SUMS -sigfile SHA256SUMS.sig
sha256sum --check SHA256SUMS
```

```sh
uv run python scripts/release.py verify <folder>
```

Pull the images by the digests in `IMAGES` to get exactly what was signed.

## Before the first release (once)

Run these on a trusted machine, in a checkout of the repository that will publish releases. `gh` is
the GitHub CLI; on Forgejo, do the same in the repository's settings.

1. Create a `release` environment that only `v*` tags may use:

   ```sh
   gh api --method PUT "repos/{owner}/{repo}/environments/release" \
     -F "deployment_branch_policy[protected_branches]=false" \
     -F "deployment_branch_policy[custom_branch_policies]=true"
   gh api --method POST "repos/{owner}/{repo}/environments/release/deployment-branch-policies" \
     -f "name=v*" -f "type=tag"
   ```

2. Create the key pair and store the private key in that environment as the secret
   `RELEASE_SIGNING_KEY`:

   ```sh
   key=$(uv run python scripts/release.py keygen) &&
     gh secret set RELEASE_SIGNING_KEY --env release <<<"$key" &&
     echo "$key"
   unset key
   ```

   The private key is shown once and written to no file. Keep a copy in a password manager, all
   of it with its first and last lines: GitHub never shows a secret again. The public key is
   written to `packaging/release-key.pub`; commit it through a pull request like any change.

3. After the first release, check that both container packages are public and linked to the
   repository.

Without the secret or the public key, the workflow stops at its first step and says so. A fork
releases with its own key pair in the same way; installs check against the key their release
carries.

On Forgejo, or for another registry, set the repository variables `IMAGE_REGISTRY` and
`IMAGE_NAMESPACE`, and the secrets `FORGE_TOKEN` and `REGISTRY_TOKEN` if the job's own token
cannot write releases or push images. `RUNNER_AMD64` and `RUNNER_ARM64` name the runners.

## Each release

1. On a branch from `dev`, set the version of every package released together (the core, the
   speaker ID service and the wire format between them), record it in the lock file, and open a
   pull request against `dev`:

   ```sh
   uv run python scripts/release.py bump 1.0.0
   uv lock
   ```

   A pre-release is `1.0.0rc1`, tagged `v1.0.0rc1`. The Surface SDK and the telemetry schema
   keep their API's version ([ADR-019](adr/ADR-019-api-versioning.md)).

2. Once it is merged, fast-forward `master` to that commit, as
   [contributing](../CONTRIBUTING.md#branches-and-merging) describes, then tag it and push the
   tag:

   ```sh
   git tag v1.0.0 && git push origin v1.0.0
   ```

The workflow refuses a tag that does not match every package's version. It builds the wheels and
both images, signs, and publishes. Until it publishes, the release is a draft, which the panel's
release check never reads; it reads only the latest published release, which on GitHub is never a
pre-release. A failed run can be re-run: it reuses the draft and replaces its assets.
