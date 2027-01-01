# Unified event output contract

Status: implemented contract. The panel editor, extension API validation, and agent renderer use this shape for built-in events, game chat, and custom console triggers.

## Scope

Every Discord-bound event uses the same `output` object, regardless of whether it originates
from a built-in preset event, a custom console trigger, game chat, or a server notification.
Event matching, enablement, routing, channel selection, and rate limiting remain event-level
concerns and are not part of this object.

The machine-readable contract is
[`agent/adapters/event-output.schema.json`](../../agent/adapters/event-output.schema.json).

## Canonical shape

```json
{
  "output": {
    "format": "embed",
    "message": { "content": "Welcome {player}!" },
    "embed": {
      "color": "#5865F2",
      "author": { "name": "TargetCS", "icon_url": "https://example.com/icon.png" },
      "title": "Player joined",
      "description": "Welcome {player}!",
      "fields": [],
      "thumbnail": "https://example.com/thumb.png",
      "image": "https://example.com/banner.png",
      "footer": { "text": "TargetCS Gaming" },
      "timestamp": false
    },
    "sender": {
      "mode": "webhook",
      "name": "TargetCS",
      "avatar_url": "https://example.com/avatar.png"
    }
  }
}
```

## Semantics

- `format` selects the Discord payload: `plain` or `embed`.
- `message.content` is optional accompanying message content. For `plain`, it is the message
  body. For `embed`, it is optional text sent alongside the embed and is editable in the panel.
- `embed` is present only when `format` is `embed`. It supports color, author, title, URL,
  description, up to 25 fields, thumbnail, image, footer and timestamp.
- `sender.mode` selects the Discord sender transport/identity: `bot` or `webhook`.
  `sender.name` and `sender.avatar_url` customize the webhook identity when webhook mode is
  selected. They do not change the embed author; those are separate Discord concepts.
- Event-specific channel routing and enabled state stay outside `output`.
- Channel routing is stored separately in the binding's `event_channels` map. Built-in events use
  their event IDs, and custom triggers use their stable trigger IDs; display names do not affect
  routing. The `chat` event uses the same selected channel for Discord-to-game chat.
- Every event requires its own selected channel. There is no guild-wide chat or notification
  fallback. New server start and stop events use `server_ready` and `server_stop` independently;
  the old `server_status` key is read only as a migration fallback.
- During panel/agent migration, the old per-server `chat_channel_id` becomes
  `event_channels.chat`, and the old per-server `notification_channel_id` becomes both
  `server_ready` and `server_stop`. Guild-wide integration and notification defaults are not
  imported or used.
- The legacy custom-trigger `destination` field (`chat` / `notification`) is ignored. Custom
  trigger channels are selected through `event_channels[trigger.id]`.
- Templates are expanded using the event's available placeholders before Discord delivery.
- The agent must validate the final Discord payload against Discord limits and report a useful
  event-specific error rather than silently dropping invalid properties.
- Validation is performed after template expansion. Rendered values are not silently truncated;
  over-limit fields are rejected and reported with the event ID.
- Discord HTTP, connection, and timeout failures are reported as event-output diagnostics.
  A diagnostic remains active until a later delivery succeeds; the agent does not automatically
  retry a failed send, avoiding duplicate messages when Discord accepted a request but its
  response was lost.

## Defaults and compatibility

- Missing output on an existing event means use the current legacy behavior for that event.
  Migration must not silently replace existing messages with a generic default.
- Legacy v2 keys (`message`, `embed`, `embed_style`, and `webhook`) and panel settings
  (`event_senders`, `chat_in_options`, and `adapter_config.events`) are read during the
  compatibility period and normalized into this contract.
- When both canonical and legacy values exist, canonical `output` wins per property; legacy
  values fill only missing canonical properties.
- Writes from the panel editor use only the canonical shape for event presentation. Legacy fields are retained when omitted by older clients and remain available as fallbacks during the compatibility period.
- The extension API rejects embed output without an embed object and rejects plain output containing stale embed data.
- The JSON Schema root references the output definition directly, so validating a document validates the actual contract.
- A migration must be idempotent. Re-reading and saving an already-normalized configuration
  must not change its meaning.

## Deliberate non-goals

This contract does not define console regexes, event IDs, event enablement, destination channels,
event colors stored outside embeds, retry policy, or the panel/agent synchronization protocol.
