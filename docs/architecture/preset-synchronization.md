# Preset synchronization

Status: implemented.

## Sources of truth

- Built-in presets are version 2 JSON files under `agent/adapters/presets/`.
  The agent registry reads only this directory. The extension does not maintain a
  second preset copy.
- The running agent converts each version 2 preset to the engine's runtime shape
  and reports its catalogue, including event definitions and canonical event
  outputs, in the authenticated heartbeat.
- The extension stores the latest catalogue on the owning agent record. The
  server settings editor uses that catalogue for game selection, event defaults,
  validation, and setup-file compatibility.
- Per-server changes are stored on the server/guild binding as `game_adapter`,
  `adapter_config`, and `disabled_features`. These are overrides, not edits to
  the shared preset.

## Synchronization flow

1. On startup, the agent loads and validates JSON files from
   `agent/adapters/presets/`. A malformed pattern is reported while valid
   patterns remain usable.
2. Every 30 seconds, the agent reports its current preset catalogue in the
   signed heartbeat. The panel replaces the stored catalogue for that agent;
   removed presets therefore disappear from the next catalogue rather than
   remaining as stale entries.
3. The agent fetches `/pterorelay-agent/config` after the heartbeat. The
   response contains each linked server's selected preset, canonical and legacy
   overrides, custom triggers, event channels, and disabled features.
4. The agent resolves the selected preset locally and applies the binding
   overrides. Custom-trigger overrides are keyed by stable ID; a
   `{ "id": "...", "remove": true }` tombstone removes a preset trigger without
   replacing the entire trigger list.
5. Panel edits are therefore applied on the next config poll. No manual edit to
   the agent's `config.json` is required. Legacy address/channel fields are
   imported once for compatibility; current event and preset configuration
   remains panel-owned.

## Import, export, update, and removal

- The server settings editor exports a portable `pterorelay-game` setup with
  the game ID, adapter overrides, event-channel choices, and disabled features.
- Import validates the file format and version and refuses a game ID that is
  not present in the agent's latest reported catalogue. The user reviews the
  imported values and explicitly saves them to the binding.
- Updating a built-in preset means updating its JSON file and deploying the
  agent bundle. The updated agent reports the new catalogue on its next
  heartbeat; existing binding overrides are retained and merged by event or
  trigger ID.
- Removing a built-in preset from the agent bundle removes it from the next
  catalogue. Existing bindings that still refer to a removed preset are not
  silently rewritten; the editor exposes no available matching adapter and
  the agent cannot resolve a dialect until the user selects a supported preset.
- Removing one preset custom trigger is represented by a stable-ID tombstone.
  Removing an entire game preset is a bundle/catalogue change, not a per-server
  delete operation.

## Compatibility and safety

- Version 1 presets continue to load unchanged. Version 2 presets are converted
  to the existing engine input model.
- Canonical event output is included in the heartbeat catalogue; legacy
  `message`, `embed_style`, and `webhook` fields remain available for older
  agents and older preset files.
- Binding overrides and disabled feature selections are returned by the config
  endpoint without being overwritten by heartbeat catalogue refreshes.
- Setup import is validation-only until the user saves. An unsupported game ID
  is rejected rather than silently falling back to a different game.
- The registry cache is process-local. Deploying a changed preset bundle and
  restarting/updating the agent reloads the preset files as a whole.
