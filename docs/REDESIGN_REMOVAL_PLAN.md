# PteroRelay lightweight redesign and removal plan

**Target branch:** `refactor/lightweight-channel-access`  
**Baseline:** `main` at `bb47a8a524522acafbb0d3522a104729d31cbb9d`  
**Scope:** remove panel-managed Discord role administration and non-essential panel features while retaining the current agent deployment/topology and the advanced game-event pipeline.

This document is an implementation plan, not a destructive schema change. Existing installations must continue to work until the replacement channel authorization path is implemented and verified.

## 1. Accepted design decisions

| Area | Decision | Consequence |
|---|---|---|
| Discord access | Channel-based | Server owners configure access with Discord channel visibility and permission overwrites. PteroRelay must enforce a server-specific allowed command channel and must not silently fall back to role authorization. |
| Agent architecture | Retain current architecture | Keep the existing panel extension + agent running as a Pterodactyl server (or the documented Docker alternative), HMAC API, heartbeat, agent bundle/update flow, and Wings console transport. Do not introduce a central hosted bot or new service. |
| Game integration | Advanced | Keep built-in game presets, per-server overrides, pattern testing, import/export, custom console triggers, event formatting, and WebSocket with polling fallback. |
| Panel extension | Minimal | Keep linking, essential Discord/server/channel configuration, agent status/health, and the API boundary. Remove role administration and secondary administration utilities. |

## 2. Target feature boundary

### Keep (core)

- Agent registration, secret/HMAC authentication, replay protection, heartbeat, bundle delivery, and automatic agent update.
- Discord guild linking using the one-time `/link` code flow and panel-admin recovery/linking.
- Server-to-guild binding and per-server channel configuration.
- `/status`, `/info`, `/start`, `/stop`, `/restart`, and restricted `/console`.
- Two-way game chat: Discord-to-game through the configured broadcast command, and game-to-Discord through webhook delivery.
- Start/stop/crash notifications.
- Built-in game adapters and presets, custom pattern overrides, pattern tester, import/export, and custom triggers.
- Console WebSocket with polling fallback, event de-duplication/cooldowns, and safe escaping of console-originated text.
- Audit records for power and console actions (and failed authorization attempts); do not store chat/console payload text.
- Agent online/offline state and last heartbeat in the minimal panel screen.

### Remove or defer

- PteroRelay-managed Discord role synchronization, role CRUD/cache, per-role permission matrix, and per-role chat permission/labels/colours.
- In-game rank/label and colour derived from PteroRelay role configuration. Use the Discord member display name/avatar for webhook identity; do not make role membership a prerequisite for relay delivery.
- Modpack version tracking, version visibility toggles, update announcements, and configurable update ping role.
- Community preset library browsing/fetching and its remote index generation/runtime fetch path. Keep repository-maintained built-in presets and user JSON import/export.
- GitHub update checker and configurable remote preset repository setting, where it is only used by those removed functions. Keep agent self-update from the panel bundle.
- Setup checklist and PHP advisory UI. Keep actionable agent connection/heartbeat errors; do not remove HMAC/replay diagnostics needed for support.
- Uptime history and live status-message scheduler/commands (`/uptime`, `/setstatusmsg`, `/removestatusmsg`) unless a concrete deployment still depends on them.
- `/server manage` and `/settings` if they duplicate the core slash commands and panel link. Prefer direct slash commands plus a panel URL in `/info`.
- Slovenian translations if English is the only maintained locale after a repository-wide usage check. This is low priority and should not be mixed into the authorization migration.
- Unused deployment wizard steps and multi-agent management UI only after confirming the current agent-per-install model does not rely on them. Do not change the runtime topology in this redesign.

## 3. Channel authorization model (security-critical)

The current code path authorizes actions using Discord role IDs stored in `ext_pterorelay_discord_roles` and `ext_pterorelay_role_permissions`. Those checks must be replaced before those tables or fields are removed.

1. Add a **per-server command channel** setting to each server/guild binding (`ext_pterorelay_server_guild.command_channel_id`). Do not restore the old guild-wide `command_channel_id`: multiple game servers in one guild need independent command boundaries.
2. Keep chat and notification destinations separate:
   - `chat_channel_id`: two-way game chat and custom-trigger chat destination;
   - `notification_channel_id`: start/stop/crash and notification-destination triggers;
   - `command_channel_id`: slash-command entry point for this specific game server.
3. For a server-targeted interaction, require the interaction's guild ID to match the linked guild and its channel ID to match that server binding's configured command channel. Fail closed when no command channel is configured; show a clear setup error instead of falling back to role checks or allowing commands everywhere.
4. Configure Discord channel permission overwrites outside PteroRelay. Only members who can view and use the selected channel can invoke the commands there. Explain that anyone admitted to a command channel inherits the command set exposed there; recommend a separate tightly restricted channel for `/console` if console access should be narrower than ordinary power/status access.
5. Verify the channel and guild again in the extension before executing power/console operations. The agent must never become the authorization authority; it forwards the Discord user, guild, channel, server, and action context to the extension.
6. Keep Pterodactyl panel permissions as a second boundary for panel-originated operations. Never infer access from a channel name or a cached channel list.
7. Audit allowed and denied sensitive actions with user, guild, channel, server, action, and outcome. Continue hashing/length-only handling for console/chat payloads; never write raw command or chat text to the audit table.

**Important:** channel membership is the chosen access policy, not a global Discord role system. If distinct power and console groups are needed, configure distinct channels and expose the corresponding command in the appropriate channel; do not recreate role permissions inside PteroRelay.

## 4. Database inventory and migration plan

Do not edit or rewrite historical migrations. Add forward-only migrations with safe rollback behaviour. Take a database backup before deploying the eventual destructive migration.

### Existing tables

| Table | Current purpose | Target |
|---|---|---|
| `ext_pterorelay_agents` | Agent identity, encrypted/hashed secret storage, version, heartbeat, bot and diagnostics | **Keep.** Retain only fields used by current agent authentication/health after a usage audit. |
| `ext_pterorelay_guilds` | Discord guild identity, locale, notification/integration channel | **Keep.** Keep guild identity and notification fallback. Remove stale channel/cache fields only after reference audit. |
| `ext_pterorelay_server_guild` | Server binding, adapter config, chat/event routing, address/modpack metadata | **Keep and simplify.** Add per-binding `command_channel_id`; retain `enabled`, adapter settings, chat and notification routing. |
| `ext_pterorelay_discord_roles` | Cached Discord role metadata | **Drop in final cleanup** after all role sync/UI/API reads are gone. |
| `ext_pterorelay_role_permissions` | Per-role view/power/console/configure/chat permissions and in-game chat labels/colours | **Drop in final cleanup** only after channel authorization is live and covered by tests. |
| `ext_pterorelay_discord_channels` | Cached channel metadata and send/webhook flags | **Likely drop.** Replace with Discord channel IDs entered/selected in the minimal UI; retain only if the current channel selector demonstrably requires it. |
| `ext_pterorelay_audit_logs` | Sensitive action audit trail | **Keep.** Extend only if channel context is not already present in metadata. |
| `ext_pterorelay_link_codes` | Expiring one-time guild-link codes | **Keep.** Required for Discord-side linking. |

### Existing migration history and implications

- `2026_10_06_000001_create_ext_pterorelay_tables.php`: creates agents, guilds, server bindings, Discord role/role-permission tables, and audit logs. Do not edit this migration.
- `2026_10_07_000001_add_ext_pterorelay_integration.php`: adds chat/event fields, role chat labels/colours, and the cached Discord channels table. Role-only fields and the channel cache are removal candidates.
- `2026_10_07_000002_add_ext_pterorelay_disabled_features.php`: `disabled_features` supports the advanced adapter event switches; **keep**.
- `2026_10_07_000003_add_ext_pterorelay_agent_server.php`: `server_uuid` associates the agent with its own Pterodactyl server; **keep** while retaining the current deployment architecture.
- `2026_10_08_000001_add_ext_pterorelay_link_codes.php`: one-time link codes; **keep**.
- `2026_10_08_000002_add_ext_pterorelay_agent_diagnostics.php`: bot/diagnostic heartbeat data; keep the minimum health fields used by the minimal admin screen and support.
- `2026_10_09_000001_drop_ext_pterorelay_unused_columns.php`: historical removal of guild-wide command channel and live status message columns. Do not reverse it; add the new command channel to the server binding instead.
- `2026_10_09_000002_add_ext_pterorelay_server_notification_channel.php`: per-server notification channel; **keep**.
- `2026_10_14_000001_add_ext_pterorelay_server_address.php` and `2026_10_14_000002_add_ext_pterorelay_mods_url.php`: optional public server info. Keep address if `/info` still uses it; mods URL can be removed with the modpack/info extras after command usage is removed.
- `2026_10_26_000001_add_ext_pterorelay_modpack_version.php` and `2026_11_08_000001_add_ext_pterorelay_version_options.php`: modpack version, show/announce switches, and update role. Removal candidates as a group.

### Proposed forward migrations

**Migration A — add channel access (non-destructive):**
- Add nullable `command_channel_id` (Discord snowflake string, length 20) to `ext_pterorelay_server_guild`.
- Do not automatically copy the old guild-level channel setting: that column was already dropped, and a guild-wide channel is ambiguous when several servers share one guild.
- During rollout, require each binding to be configured. Provide an admin-visible “command channel not configured” state.
- No table or data deletion in this migration.

**Migration B — remove role authorization (destructive, after cutover):**
- Drop `ext_pterorelay_role_permissions` and `ext_pterorelay_discord_roles`.
- Drop any remaining role-only columns or role cache references after checking exact schema and code use.
- Preserve `ext_pterorelay_audit_logs`, `ext_pterorelay_link_codes`, and server/guild bindings.
- If a deployment needs a staged compatibility window, leave the tables unused for one release and drop them in the following release.

**Migration C — remove channel cache (conditional):**
- Drop `ext_pterorelay_discord_channels` only after the UI/API no longer reads or writes it.
- Channel IDs are stored on the binding/guild fields, so the cache must not be the source of authorization truth.

**Migration D — remove optional modpack/version fields:**
- Drop `modpack_version`, `show_version`, `announce_updates`, and `update_role_id`.
- Drop `mods_url` only if `/info` no longer displays it; keep `address` while `/info` depends on it.
- Remove fields from validation, API responses, TypeScript types, and tests in the same release as the migration.

Avoid a single migration that both changes authorization and deletes role data. The channel cutover and role-table deletion must be separately deployable.

## 5. Repository dependency map

### Panel extension

- `extension/routes/server.php`: server binding/configuration API, link flow, channel routing, and current authorization-related data access. Update request validation and response shape for per-binding `command_channel_id`; remove role/channel cache CRUD only after frontend and agent callers are migrated.
- `extension/routes/agent.php`, `extension/src/Http/Controllers/AgentController.php`, and `extension/src/Http/Middleware/AuthenticateAgent.php`: preserve agent endpoints, HMAC authentication, replay protection, command forwarding, heartbeat, and bundle/update behaviour. Add channel context to sensitive action requests and validate it server-side.
- `extension/src/Http/Controllers/AdminController.php`: reduce to agent credential/health management and essential recovery/diagnostics. Remove update-checker and PHP advisory endpoints only after confirming no other consumer.
- `extension/src/client/screens/ServerSettings.tsx`: replace role matrix/channel cache selectors with command, chat, and notification channel settings; retain the advanced game configuration, trigger editor, import/export and pattern tester.
- `extension/src/client/screens/AdminSettings.tsx`, `SetupChecklist.tsx`, and `AgentDeploy.tsx`: reduce to agent status/credentials and a minimal deployment/linking path. Remove checklist/advisory/update UI only after routes and tests are removed.
- `extension/database/migrations/`: append the forward migrations above; never rewrite released migrations.
- `extension/package.json` / `package-lock.json`: React, React DOM, TanStack Query, TypeScript, Vite, Tailwind and Vitest remain necessary for the panel frontend. Do not remove them as part of feature trimming.

### Agent and game pipeline

- `agent/bot.py`: command registration, interaction routing, channel checks, server selection and event dispatch. Remove role fetching/sync and role-based visibility/authorization; retain core slash commands and advanced game integration.
- `agent/chat_relay.py` and `agent/adapters/formatters.py`: preserve webhook relay identity, escaping, formatting, event embeds and game-to-Discord delivery. Remove role-label/colour lookup and use a safe neutral/default formatting path.
- `agent/adapters/engine.py`, `agent/adapters/registry.py`, `agent/adapters/presets/*.json`: **keep**. These are the advanced integration core, including regex matching, captures, cooldowns and game-specific event parsing.
- `agent/agent_client.py`, `agent/wings_console.py`, `agent/update_agent.py`: **keep**. Required for panel API, Wings WebSocket/polling, and agent self-update.
- `agent/i18n.py`: optional later cleanup; remove a locale only after checking command/help strings and tests.
- `agent/requirements.txt`: retain `discord.py` (Discord API/commands), `aiohttp` (async HTTP/WebSocket), `python-dotenv` (configuration), and `regex` (advanced pattern matching). None is made redundant by this redesign.

### Presets, scripts and tests

- Keep built-in presets under `agent/adapters/presets/` and their validation/tests.
- Remove `presets/`, `scripts/build_preset_index.py`, `tests/test_preset_library.py`, and remote preset-fetch logic only if no supported release/import path references them. Preserve JSON import/export and local preset validation.
- Keep `scripts/build_agent_bundle.py`, `scripts/package_extension.py`, release scripts, CI, panel checks and agent bundle tests.
- Update README, changelog, privacy/data-retention docs, and screenshots to stop promising role management, role labels, community preset browsing, version announcements, and removed commands.

## 6. Command surface after cleanup

| Command | Decision |
|---|---|
| `/link` | Keep; guild linking only for a member with Discord Manage Server. |
| `/status` | Keep; only show servers whose configured command channel is the current channel (or require explicit selection with the same channel check). |
| `/info` | Keep; server status, player count, address and optional panel link. Remove uptime/modpack/version extras. |
| `/start`, `/stop`, `/restart` | Keep; require server-specific command channel and extension-side Pterodactyl permission checks. |
| `/console` | Keep; require a dedicated restricted command channel or equivalent channel boundary and extension-side authorization. |
| `/server manage`, `/settings` | Remove if they duplicate direct commands and panel navigation. |
| `/uptime`, `/setstatusmsg`, `/removestatusmsg` | Remove with uptime persistence/live-message scheduler. |
| Chat and event relays | Keep; these are event listeners/pipeline functions, not role-management features. |

For ambiguous commands (multiple servers bound to one guild), require an explicit server selection and validate that the interaction channel matches the selected binding. Never pick a server merely because it is the only one returned by an unfiltered role query.

## 7. Safe implementation sequence

1. **Inventory and tests:** map every role/channel-cache/modpack/uptime/update-check reference in PHP, TSX, Python, README and tests. Record current schema and run the existing full test suite.
2. **Channel schema and UI:** add Migration A; expose per-server command channel; keep old role tables temporarily. Validate guild/channel ownership when saving.
3. **Authorization cutover:** implement one shared server-side channel authorization check; pass interaction channel context from the bot; reject missing/mismatched channels. Add negative tests for wrong guild, wrong channel, missing channel, unlinked server, stale binding, and denied panel power permissions.
4. **Core regression tests:** verify status, power actions, console, Discord-to-game chat, game-to-Discord webhook, notifications, built-in events, custom triggers, duplicate suppression, and WebSocket-to-poll fallback.
5. **Remove role UI/API:** delete role management screens/routes/sync code and role-based visibility. Keep role tables for one compatibility release if needed.
6. **Remove optional features:** remove modpack/version announcements, remote community preset browsing/update checker, uptime/live status messages and duplicate commands. Keep advanced custom patterns/triggers and built-in presets.
7. **Destructive migrations:** only after all supported code paths are free of role references, apply Migrations B–D. Back up first; test both fresh install and upgrade from the previous released schema.
8. **Docs and release:** update README, privacy/security notes, changelog, extension package and deployment instructions. Run CI, panel integration tests, and a real-panel smoke test before tagging.

## 8. Acceptance criteria

- No PteroRelay role-sync UI, role cache, role permission matrix, or role-based command authorization remains.
- Every sensitive server action is checked against the exact guild + per-server command channel at the extension boundary.
- A missing or incorrect channel fails closed; no legacy role-based or unrestricted fallback exists.
- Panel power permissions and HMAC/replay protections remain enforced.
- Current agent topology and update path are unchanged.
- Advanced game presets, overrides, custom triggers, pattern tester/import/export, chat relay and event formatting remain functional.
- WebSocket and polling fallback both continue to deliver events without duplicate spam.
- Existing guild links and server bindings survive upgrade; no historical migration is rewritten.
- Tests cover both a fresh installation and an upgrade with existing guild/server/role data.
- Removed data is documented and a database backup/rollback procedure is provided.

## 9. Explicit non-goals

- No hosted SaaS bot, central agent, or new infrastructure.
- No rewrite of the adapter engine or custom trigger format.
- No replacement of Pterodactyl/Wings power and console APIs.
- No deletion of role tables before the channel authorization path is deployed and verified.
