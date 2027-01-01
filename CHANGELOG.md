# Changelog

Notable changes are documented here for each published release. Unreleased work is
listed under **Unreleased**. Versions follow the extension manifest in
`extension/extension.json`.

## Unreleased

### Added
- Canonical event output configuration shared by built-in events, game chat and
  custom triggers, with plain-message and embed formats.
- Optional message content accompanying embeds, configurable sender identity and
  webhook avatar/name settings.
- Agent diagnostics for invalid event output and Discord delivery failures.
- Regression coverage for canonical output validation, synchronization and
  delivery behavior.

### Changed
- Panel-to-agent configuration synchronization supports canonical output while
  retaining legacy configuration compatibility.
- Canonical Discord message content supports Discord's 2,000-character limit.
- Oversized embed payloads are reported instead of being silently truncated.
- Delivery diagnostics are isolated by server and retained until successful
  delivery.

### Security
- Hardened administrative and agent API validation, authentication and access
  control.
