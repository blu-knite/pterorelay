# Releasing PteroRelay

This document describes the release process. Do not publish a tag until the
release candidate has passed the checks below and the release owner has approved
the version.

## Version source of truth

The following values must match:

- `extension/extension.json` — extension manifest version.
- `extension/package.json` — frontend package version.
- `agent/agent_client.py` — version sent in signed agent requests.

The release script updates all three together. The extension package embeds the
agent bundle, so build the bundle after changing the version.

## Prerequisites

- A clean checkout of the intended release branch.
- Python 3.11 and dependencies from `agent/requirements.txt`.
- PHP 8.3 or newer.
- Node.js 22 and npm.
- Docker, for the agent image and panel-backed PHP checks.
- The Pterodactyl panel source checkout in `.panel`, with
  `packages/sdk` available.
- Git push permission for the branch and version tag.

Back up the production panel database before installing or upgrading the
extension. Test upgrades on a staging panel first.

## Pre-release checklist

- [ ] Review the Unreleased changelog and remove entries that are not in the build.
- [ ] Confirm the extension manifest's panel and SDK compatibility requirements.
- [ ] Verify the full CI workflow is green on the release commit.
- [ ] Test a clean install on a supported Pterodactyl 2.0 panel.
- [ ] Test upgrading a previous installation with existing database records.
- [ ] Verify migration rollback and re-application on a disposable database.
- [ ] Deploy the bundled agent and verify heartbeat/configuration synchronization.
- [ ] Verify bot and webhook event delivery in a test Discord guild.
- [ ] Verify the generated extension archive contains the manifest, built UI,
  migrations, routes, source and bundled agent.
- [ ] Review generated checksum and archive size.
- [ ] Confirm the target release version and obtain release approval.

## Build and publish

Run from the repository root on the release branch:

```sh
python scripts/release.py --bump
```

Or provide an explicit version:

```sh
python scripts/release.py 0.6.0-beta.12
```

The script runs Python tests and compilation, PHP syntax checks, panel-backed
PHPStan/Pest checks, frontend typecheck/tests/build, agent bundle generation,
extension packaging and the Docker image build. It then commits the versioned
release, creates an annotated `v<version>` tag and pushes the current HEAD and
tag. GitHub Actions builds the release artifacts and publishes the GitHub
Release from the tag.

For a local build without creating a commit or tag:

```sh
python scripts/release.py --bump --no-push
```

Use `--skip-docker` only when the Docker image build is performed separately.
Use `--skip-panel-check` only when panel-backed PHP checks have already been
run and recorded; it is not appropriate for a final release candidate.

## Artifacts

The workflow publishes the `.pteroext` extension archive, stable download name,
agent bundle, Docker deployment files and environment example. Verify the
published release assets and SHA-256 checksum before installing them.

## Post-release verification

- [ ] Confirm the GitHub Release is published with the intended tag and assets.
- [ ] Download the archive from the release and verify its checksum.
- [ ] Install it on staging using the panel extension installer.
- [ ] Restart the agent and confirm its reported version matches the extension.
- [ ] Verify a heartbeat, configuration sync, chat relay and one built-in event.
- [ ] Record the release and any known limitations in the changelog.
