import config_helpers  # noqa: F401
import unittest
from types import SimpleNamespace

import discord

from handlers.game_chat import _render_canonical_output, _render_url


class CanonicalOutputRendererTests(unittest.TestCase):
    def setUp(self):
        self.event = SimpleNamespace(
            kind="custom",
            player="Alice Smith",
            message="",
            rank=None,
            raw="KICK Alice Smith griefing",
            custom_captures={"player": "Alice Smith", "reason": "bad behavior"},
        )

    def test_embed_renders_all_components_and_encodes_url_values(self):
        output = {
            "format": "embed",
            "embed": {
                "color": "#FF0000",
                "url": "https://example.com/player/{player}?reason={reason}",
                "author": {
                    "name": "Moderation: {reason}",
                    "url": "https://example.com/{reason}",
                    "icon_url": "https://example.com/{player}.png",
                },
                "title": "Action for {player}",
                "description": "{player} was removed",
                "fields": [{"name": "Reason", "value": "{reason}", "inline": True}],
                "thumbnail": "https://example.com/thumb/{reason}.png",
                "image": "https://example.com/image/{player}.png",
                "footer": {"text": "Server: {server}", "icon_url": "https://example.com/footer/{reason}.png"},
                "timestamp": True,
            },
            "sender": {
                "mode": "webhook",
                "name": "{player}",
                "avatar_url": "https://example.com/avatar/{reason}.png",
            },
        }

        content, embed, username, avatar, webhook = _render_canonical_output(
            output, self.event, "TargetCS #1", {}
        )

        self.assertIsNone(content)
        self.assertIsInstance(embed, discord.Embed)
        self.assertEqual(embed.title, "Action for Alice Smith")
        self.assertEqual(embed.description, "Alice Smith was removed")
        self.assertEqual(embed.url, "https://example.com/player/Alice%20Smith?reason=bad%20behavior")
        self.assertEqual(embed.author.name, "Moderation: bad behavior")
        self.assertEqual(embed.author.url, "https://example.com/bad%20behavior")
        self.assertEqual(embed.author.icon_url, "https://example.com/Alice%20Smith.png")
        self.assertEqual(embed.fields[0].name, "Reason")
        self.assertEqual(embed.fields[0].value, "bad behavior")
        self.assertTrue(embed.fields[0].inline)
        self.assertEqual(embed.thumbnail.url, "https://example.com/thumb/bad%20behavior.png")
        self.assertEqual(embed.image.url, "https://example.com/image/Alice%20Smith.png")
        self.assertEqual(embed.footer.text, "Server: TargetCS #1")
        self.assertEqual(embed.footer.icon_url, "https://example.com/footer/bad%20behavior.png")
        self.assertEqual(username, "Alice Smith")
        self.assertEqual(avatar, "https://example.com/avatar/bad%20behavior.png")
        self.assertTrue(webhook)
        self.assertIsNotNone(embed.timestamp)

    def test_embed_preserves_optional_message_content(self):
        output = {
            "format": "embed",
            "message": {"content": "Additional context for {player}"},
            "embed": {"title": "Notice"},
            "sender": {"mode": "bot"},
        }
        content, embed, username, avatar, webhook = _render_canonical_output(
            output, self.event, "TargetCS", {}
        )
        self.assertEqual(content, "Additional context for Alice Smith")
        self.assertIsInstance(embed, discord.Embed)
        self.assertIsNone(username)
        self.assertIsNone(avatar)
        self.assertFalse(webhook)

    def test_bot_sender_does_not_inherit_webhook_identity(self):
        output = {
            "format": "embed",
            "embed": {"title": "Notice", "author": {"name": "TargetCS"}},
            "sender": {"mode": "bot", "name": "stale", "avatar_url": "https://example.com/stale.png"},
        }
        _, embed, username, avatar, webhook = _render_canonical_output(
            output, self.event, "TargetCS", {}
        )
        self.assertIsNotNone(embed)
        self.assertIsNone(username)
        self.assertIsNone(avatar)
        self.assertFalse(webhook)
        self.assertEqual(embed.author.name, "TargetCS")

    def test_plain_message_uses_named_captures(self):
        output = {
            "format": "plain",
            "message": {"content": "{player}: {reason}"},
            "sender": {"mode": "webhook", "name": "Moderation"},
        }
        content, embed, username, avatar, webhook = _render_canonical_output(
            output, self.event, "TargetCS", {}
        )
        self.assertEqual(content, "Alice Smith: bad behavior")
        self.assertIsNone(embed)
        self.assertEqual(username, "Moderation")
        self.assertIsNone(avatar)
        self.assertTrue(webhook)

    def test_builtin_event_defaults_and_panel_overrides_use_canonical_renderer(self):
        from adapters.event_model import normalize_event_output

        binding = {
            "event_colors": {"join": "#57F287"},
            "adapter_config": {
                "events": {
                    "join": {
                        "embed_style": {"title": "Welcome", "footer": {"text": "TargetCS"}},
                        "output": {
                            "format": "embed",
                            "embed": {"description": "Hello {player}"},
                            "sender": {"mode": "webhook", "name": "TargetCS"},
                        },
                    }
                }
            },
        }
        default_output = {
            "format": "embed",
            "message": {"content": "Alice joined"},
            "embed": {"color": "#57F287", "description": "Alice joined"},
        }
        output = normalize_event_output("join", default_output, binding)
        event = SimpleNamespace(
            kind="join", player="Alice", message=None, rank=None, raw="Alice joined",
            custom_captures={},
        )

        _, embed, username, avatar, webhook = _render_canonical_output(
            output, event, "TargetCS", binding
        )

        self.assertEqual(embed.title, "Welcome")
        self.assertEqual(embed.description, "Hello Alice")
        self.assertEqual(embed.color.value, 0x57F287)
        self.assertEqual(embed.footer.text, "TargetCS")
        self.assertEqual(username, "TargetCS")
        self.assertIsNone(avatar)
        self.assertTrue(webhook)

    def test_native_chat_accepts_panel_canonical_output(self):
        from adapters.event_model import normalize_event_output

        binding = {
            "adapter_config": {
                "events": {
                    "chat": {
                        "output": {
                            "format": "plain",
                            "message": {"content": "[{server}] {player}: {message}"},
                            "sender": {"mode": "bot"},
                        }
                    }
                }
            }
        }
        event = SimpleNamespace(
            kind="chat", player="Alice", message="hello", rank=None, raw="Alice: hello",
            custom_captures={},
        )
        output = normalize_event_output("chat", {}, binding)
        content, embed, username, avatar, webhook = _render_canonical_output(
            output, event, "TargetCS", binding
        )
        self.assertEqual(content, "[TargetCS] Alice: hello")
        self.assertIsNone(embed)
        self.assertIsNone(username)
        self.assertIsNone(avatar)
        self.assertFalse(webhook)

    def test_url_renderer_encodes_capture_values_without_encoding_static_url(self):
        self.assertEqual(
            _render_url("https://example.com/{player}?q={reason}", {
                "player": "Alice & Bob", "reason": "bad / unsafe",
            }),
            "https://example.com/Alice%20%26%20Bob?q=bad%20%2F%20unsafe",
        )


    def test_canonical_chat_output_overrides_legacy_chat_settings(self):
        from adapters.event_model import normalize_event_output

        binding = {
            "chat_in_options": {
                "format": "embed",
                "sender": "webhook",
                "template": "LEGACY {message}",
                "name": "Legacy name",
                "icon": "https://example.com/legacy.png",
                "title": "Legacy title",
                "color": "#FF0000",
            },
            "adapter_config": {
                "events": {
                    "chat": {
                        "output": {
                            "format": "plain",
                            "message": {"content": "CANONICAL {player}: {message}"},
                            "sender": {"mode": "bot"},
                        }
                    }
                }
            },
        }
        output = normalize_event_output("chat", {}, binding)
        event = SimpleNamespace(
            kind="chat", player="Alice Smith", message="hello", rank=None,
            raw="Alice Smith: hello", custom_captures={},
        )
        content, embed, username, avatar, webhook = _render_canonical_output(
            output, event, "TargetCS", binding
        )

        self.assertEqual(content, "CANONICAL Alice Smith: hello")
        self.assertIsNone(embed)
        self.assertIsNone(username)
        self.assertIsNone(avatar)
        self.assertFalse(webhook)

    def test_canonical_output_precedence_is_consistent_for_builtin_events(self):
        from adapters.event_model import normalize_event_output

        event_ids = ("join", "leave", "death", "advancement", "broadcast", "server_ready", "server_stop")
        for event_id in event_ids:
            with self.subTest(event=event_id):
                binding = {
                    "event_colors": {event_id: "#FF0000"},
                    "event_senders": {event_id: {"mode": "webhook", "name": "Legacy sender"}},
                    "adapter_config": {
                        "events": {
                            event_id: {
                                "embed_style": {"title": "Legacy title"},
                                "output": {
                                    "format": "embed",
                                    "embed": {"title": f"Canonical {event_id}", "description": "{player}"},
                                    "sender": {"mode": "bot"},
                                },
                            }
                        }
                    },
                }
                output = normalize_event_output(event_id, {
                    "format": "plain",
                    "message": "Legacy preset message",
                    "output": {
                        "format": "plain",
                        "message": {"content": "Preset canonical message"},
                        "sender": {"mode": "webhook", "name": "Preset sender"},
                    },
                }, binding)

                self.assertEqual(output["format"], "embed")
                self.assertEqual(output["embed"]["title"], f"Canonical {event_id}")
                self.assertEqual(output["sender"], {"mode": "bot"})


if __name__ == "__main__":
    unittest.main()
