import config_helpers  # noqa: F401
import unittest
from contextlib import ExitStack
from unittest.mock import AsyncMock, Mock, patch

import discord

import handlers.game_chat as game_chat
from adapters.engine import GameEvent
from adapters.registry import resolve


class CanonicalOutputDeliveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.channel = Mock(spec=discord.TextChannel)
        self.stack.enter_context(patch.object(
            game_chat.m_client.bot, "get_channel", return_value=self.channel
        ))
        self.stack.enter_context(patch.object(
            game_chat.m_channels, "event_channel_id", return_value="123"
        ))
        self.stack.enter_context(patch.object(
            game_chat.m_access, "configured_servers", return_value={"srv": "TargetCS"}
        ))
        self.post_bot = self.stack.enter_context(patch.object(
            game_chat.CHAT_RELAY, "post_bot", new_callable=AsyncMock
        ))
        self.post_embed = self.stack.enter_context(patch.object(
            game_chat.CHAT_RELAY, "post_embed", new_callable=AsyncMock
        ))
        self.post_plain = self.stack.enter_context(patch.object(
            game_chat.CHAT_RELAY, "post_plain", new_callable=AsyncMock
        ))
        self.post_event = self.stack.enter_context(patch.object(
            game_chat.CHAT_RELAY, "post_event", new_callable=AsyncMock
        ))

    async def test_custom_trigger_uses_canonical_bot_embed_and_message_content(self):
        event = GameEvent(
            kind="custom",
            custom_name="moderation",
            custom_output={
                "format": "embed",
                "message": {"content": "Context: {reason}"},
                "embed": {"title": "Action for {player}"},
                "sender": {"mode": "bot"},
            },
            custom_captures={"player": "Alice", "reason": "griefing"},
            player="Alice",
            message=None,
            rank=None,
            raw="moderation event",
        )

        await game_chat.deliver_game_event("srv", {"guild_id": "guild", "dialect": resolve("minecraft-java")}, event)

        self.post_bot.assert_awaited_once()
        kwargs = self.post_bot.await_args.kwargs
        self.assertEqual(kwargs["text"], "Context: griefing")
        self.assertEqual(kwargs["embed"].title, "Action for Alice")
        self.post_embed.assert_not_awaited()
        self.post_plain.assert_not_awaited()

    async def test_explicit_custom_trigger_output_wins_over_same_id_builtin_event_output(self):
        custom_output = {
            "format": "embed",
            "message": {"content": None},
            "embed": {"title": "Custom CallAdmin", "fields": [
                {"name": "Reporter", "value": "{reporterid}", "inline": True},
            ]},
            "sender": {"mode": "bot"},
        }
        event = GameEvent(
            kind="custom",
            custom_name="calladmin",
            custom_output=custom_output,
            custom_output_override=True,
            custom_captures={"reporterid": "STEAM_0:1:123"},
            player=None,
            message=None,
            rank=None,
            raw="CallAdmin report",
        )
        binding = {
            "guild_id": "guild",
            "dialect": resolve("minecraft-java"),
            "adapter_config": {"events": {"calladmin": {"output": {
                "format": "embed",
                "embed": {"title": "Preset CallAdmin"},
                "sender": {"mode": "bot"},
            }}}},
        }
        await game_chat.deliver_game_event("srv", binding, event)
        self.post_bot.assert_awaited_once()
        embed = self.post_bot.await_args.kwargs["embed"]
        self.assertEqual(embed.title, "Custom CallAdmin")
        self.assertEqual(embed.fields[0].value, "STEAM_0:1:123")

    async def test_custom_trigger_uses_canonical_webhook_sender(self):
        event = GameEvent(
            kind="custom",
            custom_name="moderation",
            custom_output={
                "format": "plain",
                "message": {"content": "{player}: {reason}"},
                "sender": {
                    "mode": "webhook",
                    "name": "Moderator",
                    "avatar_url": "https://example.com/{player}.png",
                },
            },
            custom_captures={"player": "Alice Smith", "reason": "griefing"},
            player="Alice Smith",
            message=None,
            rank=None,
            raw="moderation event",
        )

        await game_chat.deliver_game_event("srv", {"guild_id": "guild", "dialect": resolve("minecraft-java")}, event)

        self.post_plain.assert_awaited_once_with(
            self.channel,
            "Alice Smith: griefing",
            username="Moderator",
            avatar_url="https://example.com/Alice%20Smith.png",
            content_limit=2000,
        )
        self.post_bot.assert_not_awaited()

    async def test_builtin_event_uses_panel_canonical_output(self):
        event = GameEvent(
            kind="join",
            custom_name=None,
            custom_output=None,
            player="Alice",
            message=None,
            rank=None,
            raw="Alice joined",
            custom_captures={},
        )
        binding = {
            "guild_id": "guild",
            "dialect": resolve("minecraft-java"),
            "adapter_config": {
                "events": {
                    "join": {
                        "output": {
                            "format": "embed",
                            "embed": {"title": "Welcome {player}"},
                            "sender": {"mode": "bot"},
                        }
                    }
                }
            },
        }

        await game_chat.deliver_game_event("srv", binding, event)

        self.post_bot.assert_awaited_once()
        self.assertEqual(self.post_bot.await_args.kwargs["embed"].title, "Welcome Alice")
        self.post_embed.assert_not_awaited()

    async def test_oversized_canonical_embed_is_rejected_and_reported(self):
        event = GameEvent(
            kind="join", custom_name=None, custom_output=None, player="Alice",
            message=None, rank=None, raw="Alice joined", custom_captures={},
        )
        binding = {
            "guild_id": "guild",
            "dialect": resolve("minecraft-java"),
            "adapter_config": {
                "events": {
                    "join": {
                        "output": {
                            "format": "embed",
                            "embed": {"description": "x" * 4097},
                            "sender": {"mode": "bot"},
                        }
                    }
                }
            },
        }
        with patch.dict(game_chat.EVENT_OUTPUT_PROBLEMS, {}, clear=True):
            with self.assertLogs("ptero-bot", level="WARNING"):
                await game_chat.deliver_game_event("srv", binding, event)
            self.assertIn(("srv", "join"), game_chat.EVENT_OUTPUT_PROBLEMS)
            self.assertIn("maximum 4096", game_chat.EVENT_OUTPUT_PROBLEMS[("srv", "join")])
            self.post_bot.assert_not_awaited()
            self.post_embed.assert_not_awaited()

    async def test_valid_canonical_output_clears_previous_validation_problem(self):
        event = GameEvent(
            kind="join", custom_name=None, custom_output=None, player="Alice",
            message=None, rank=None, raw="Alice joined", custom_captures={},
        )
        binding = {
            "guild_id": "guild",
            "dialect": resolve("minecraft-java"),
            "adapter_config": {
                "events": {
                    "join": {
                        "output": {
                            "format": "plain",
                            "message": {"content": "Welcome {player}"},
                            "sender": {"mode": "bot"},
                        }
                    }
                }
            },
        }
        with patch.dict(game_chat.EVENT_OUTPUT_PROBLEMS, {("srv", "join"): "old failure"}, clear=True):
            await game_chat.deliver_game_event("srv", binding, event)
        self.assertNotIn(("srv", "join"), game_chat.EVENT_OUTPUT_PROBLEMS)
        self.post_bot.assert_awaited_once_with(self.channel, text="Welcome Alice", content_limit=2000)

    async def test_native_game_chat_uses_panel_canonical_output(self):
        event = GameEvent(
            kind="chat",
            custom_name=None,
            custom_output=None,
            player="Alice",
            message="hello",
            rank=None,
            raw="Alice: hello",
            custom_captures={},
        )
        binding = {
            "guild_id": "guild",
            "dialect": resolve("minecraft-java"),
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
            },
        }

        await game_chat.deliver_game_event("srv", binding, event)

        self.post_bot.assert_awaited_once_with(
            self.channel, text="[TargetCS] Alice: hello", content_limit=2000
        )
        self.post_plain.assert_not_awaited()


    async def test_builtin_event_uses_canonical_plain_webhook_sender(self):
        event = GameEvent(
            kind="join", custom_name=None, custom_output=None, player="Alice",
            message=None, rank=None, raw="Alice joined", custom_captures={},
        )
        binding = {
            "guild_id": "guild",
            "dialect": resolve("minecraft-java"),
            "adapter_config": {
                "events": {
                    "join": {
                        "output": {
                            "format": "plain",
                            "message": {"content": "Welcome {player}"},
                            "sender": {
                                "mode": "webhook",
                                "name": "Server {server}",
                                "avatar_url": "https://example.com/{player}.png",
                            },
                        }
                    }
                }
            },
        }

        await game_chat.deliver_game_event("srv", binding, event)

        self.post_plain.assert_awaited_once_with(
            self.channel,
            "Welcome Alice",
            username="Server TargetCS",
            avatar_url="https://example.com/Alice.png",
            content_limit=2000,
        )
        self.post_bot.assert_not_awaited()

    async def test_native_game_chat_uses_canonical_embed_webhook_with_message_content(self):
        event = GameEvent(
            kind="chat", custom_name=None, custom_output=None, player="Alice Smith",
            message="hello", rank=None, raw="Alice Smith: hello", custom_captures={},
        )
        binding = {
            "guild_id": "guild",
            "dialect": resolve("minecraft-java"),
            "adapter_config": {
                "events": {
                    "chat": {
                        "output": {
                            "format": "embed",
                            "message": {"content": "Game chat"},
                            "embed": {"title": "{player}", "description": "{message}"},
                            "sender": {
                                "mode": "webhook",
                                "name": "Player {player}",
                                "avatar_url": "https://example.com/{player}.png",
                            },
                        }
                    }
                }
            },
        }

        await game_chat.deliver_game_event("srv", binding, event)

        self.post_embed.assert_awaited_once()
        args, kwargs = self.post_embed.await_args
        self.assertIs(args[0], self.channel)
        self.assertEqual(args[1].title, "Alice Smith")
        self.assertEqual(args[1].description, "hello")
        self.assertEqual(kwargs, {
            "text": "Game chat",
            "username": "Player Alice Smith",
            "avatar_url": "https://example.com/Alice%20Smith.png",
            "content_limit": 2000,
        })
        self.post_bot.assert_not_awaited()

    async def test_canonical_plain_output_uses_full_discord_content_limit(self):
        event = GameEvent(
            kind="join", custom_name=None, custom_output=None, player="Alice",
            message=None, rank=None, raw="Alice joined", custom_captures={},
        )
        message = "x" * 1900
        binding = {
            "guild_id": "guild",
            "dialect": resolve("minecraft-java"),
            "adapter_config": {
                "events": {
                    "join": {
                        "output": {
                            "format": "plain",
                            "message": {"content": message},
                            "sender": {"mode": "bot"},
                        }
                    }
                }
            },
        }
        await game_chat.deliver_game_event("srv", binding, event)
        self.post_bot.assert_awaited_once_with(
            self.channel, text=message, content_limit=2000,
        )

    async def test_oversized_canonical_embed_field_is_not_silently_truncated(self):
        event = GameEvent(
            kind="join", custom_name=None, custom_output=None, player="Alice",
            message=None, rank=None, raw="Alice joined", custom_captures={},
        )
        binding = {
            "guild_id": "guild",
            "dialect": resolve("minecraft-java"),
            "adapter_config": {
                "events": {
                    "join": {
                        "output": {
                            "format": "embed",
                            "embed": {"fields": [{"name": "Reason", "value": "x" * 1025}]},
                            "sender": {"mode": "bot"},
                        }
                    }
                }
            },
        }
        with patch.dict(game_chat.EVENT_OUTPUT_PROBLEMS, {}, clear=True):
            with self.assertLogs("ptero-bot", level="WARNING"):
                await game_chat.deliver_game_event("srv", binding, event)
            self.assertIn("field 1 value", game_chat.EVENT_OUTPUT_PROBLEMS[("srv", "join")])
            self.assertIn("maximum 1024", game_chat.EVENT_OUTPUT_PROBLEMS[("srv", "join")])
            self.post_bot.assert_not_awaited()

    async def test_discord_delivery_failure_is_reported_and_success_clears_it(self):
        event = GameEvent(
            kind="join", custom_name=None, custom_output=None, player="Alice",
            message=None, rank=None, raw="Alice joined", custom_captures={},
        )
        binding = {
            "guild_id": "guild",
            "dialect": resolve("minecraft-java"),
            "adapter_config": {
                "events": {
                    "join": {
                        "output": {
                            "format": "plain",
                            "message": {"content": "Welcome {player}"},
                            "sender": {"mode": "bot"},
                        }
                    }
                }
            },
        }
        with patch.dict(game_chat.EVENT_OUTPUT_PROBLEMS, {}, clear=True):
            self.post_bot.side_effect = discord.HTTPException(
                Mock(status=500, reason="Server Error", headers={}),
                "Discord delivery failed",
            )
            await game_chat.deliver_game_event("srv", binding, event)
            self.assertIn(("srv", "join"), game_chat.EVENT_OUTPUT_PROBLEMS)
            self.assertIn("Discord delivery failed", game_chat.EVENT_OUTPUT_PROBLEMS[("srv", "join")])

            self.post_bot.side_effect = None
            self.post_bot.reset_mock()
            await game_chat.deliver_game_event("srv", binding, event)
            self.assertNotIn(("srv", "join"), game_chat.EVENT_OUTPUT_PROBLEMS)
            self.post_bot.assert_awaited_once_with(self.channel, text="Welcome Alice", content_limit=2000)

    async def test_delivery_diagnostics_are_isolated_between_servers(self):
        event = GameEvent(
            kind="join", custom_name=None, custom_output=None, player="Alice",
            message=None, rank=None, raw="Alice joined", custom_captures={},
        )
        binding = {
            "guild_id": "guild",
            "dialect": resolve("minecraft-java"),
            "adapter_config": {
                "events": {
                    "join": {
                        "output": {
                            "format": "plain",
                            "message": {"content": "Welcome {player}"},
                            "sender": {"mode": "bot"},
                        }
                    }
                }
            },
        }
        failure = discord.HTTPException(
            Mock(status=500, reason="Server Error", headers={}),
            "temporary Discord failure",
        )
        self.post_bot.side_effect = [failure, None]
        with patch.dict(game_chat.EVENT_OUTPUT_PROBLEMS, {}, clear=True):
            await game_chat.deliver_game_event("srv", binding, event)
            await game_chat.deliver_game_event("srv-2", binding, event)
            self.assertIn(("srv", "join"), game_chat.EVENT_OUTPUT_PROBLEMS)
            self.assertNotIn(("srv-2", "join"), game_chat.EVENT_OUTPUT_PROBLEMS)

    async def test_builtin_event_without_canonical_settings_keeps_legacy_delivery(self):
        event = GameEvent(
            kind="join", custom_name=None, custom_output=None, player="Alice",
            message=None, rank=None, raw="Alice joined", custom_captures={},
        )
        binding = {
            "guild_id": "guild",
            "dialect": resolve("minecraft-java"),
        }

        await game_chat.deliver_game_event("srv", binding, event)

        self.post_event.assert_awaited_once()
        self.post_embed.assert_not_awaited()
        self.post_bot.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
