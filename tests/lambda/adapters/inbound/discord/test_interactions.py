"""Tests for lambda/adapters/inbound/discord/interactions.py."""

import unittest
from unittest.mock import Mock, patch
from application.dto.discord_ping_usecase_dto import (
    DiscordPingUseCaseInput,
    DiscordPingUseCaseOutput,
)
from application.dto.discord_slash_command_usecase_dto import (
    DiscordSlashCommandUseCaseInput,
)
from adapters.config import Config
from adapters.inbound.discord.interactions import dispatch, parse_interaction
from adapters.inbound.discord.command_input import prepare
from adapters.inbound.discord.dependencies import (
    IntakeDependencies,
    InteractionDependencies,
)
from tests.support.gatcha import interaction, SOURCE, APP, CommandFixture
from tests.support.architecture_regressions import ArchitectureRegressionFixture
import os
import json
from adapters.outbound.dynamodb import GatchaRepositories
from adapters import aws_runtime as runtime
from tests.support.fake_dynamodb import MemoryTable
from adapters.inbound.http.responses import RequestError
from domain.value_objects.application_command_type import ApplicationCommandType
from adapters.shared.discord.command_option_type import CommandOptionType
from adapters.shared.discord.interaction_type import InteractionType
from tests.support.interaction_types import InteractionTypeParsingFixture
from tests.support.command_history import (
    dispatch as command_history_dispatch,
    interaction as command_history_interaction,
    CommandHistoryFixture,
)
from composition import interaction_dependencies


class InteractionRoutingTests(unittest.TestCase):
    """Interaction TypeごとのUsecase呼び出しと未対応種別の拒否を確認する。"""

    def setUp(self):
        """外部通信を行わない受付依存と許可済み設定を用意する。"""
        self.config = Config(APP, b"0" * 32, frozenset({SOURCE}))
        self.responder, self.history, self.executor = Mock(), Mock(), Mock()
        self.dependencies = InteractionDependencies(
            IntakeDependencies(prepare, self.history, self.executor, self.responder)
        )

    def test_ping_invokes_ping_usecase_without_command_dependencies(self):
        """接続確認を専用DTOでUsecaseへ渡し、PONGをHTTP本文へ変換する。"""
        with patch(
            "application.usecases.discord_ping_usecase.DiscordPingUseCase.execute",
            return_value=DiscordPingUseCaseOutput(),
        ) as execute:
            self.assertEqual(
                dispatch({"type": 1}, self.config, self.dependencies),
                {
                    "type": 1,
                },
            )
        execute.assert_called_once_with(DiscordPingUseCaseInput())
        self.history.assert_not_called()
        self.executor.assert_not_called()
        self.responder.acknowledge.assert_not_called()

    def test_slash_and_both_context_menus_invoke_same_usecase(self):
        """3種類のAPPLICATION_COMMANDを同じUsecase入力へ変換する。"""
        for kind in (
            ApplicationCommandType.CHAT_INPUT,
            ApplicationCommandType.USER,
            ApplicationCommandType.MESSAGE,
        ):
            with self.subTest(kind=kind):
                incoming = interaction(name="ping")
                incoming["data"]["type"] = kind.value
                if kind != ApplicationCommandType.CHAT_INPUT:
                    incoming["data"]["target_id"] = "555555555555555555"
                with patch(
                    "application.usecases.discord_slash_command_usecase.DiscordSlashCommandUseCase.execute"
                ) as execute:
                    self.assertIsNone(
                        dispatch(incoming, self.config, self.dependencies)
                    )
                execute.assert_called_once()
                request = execute.call_args.args[0]
                self.assertIsInstance(request, DiscordSlashCommandUseCaseInput)
                self.assertEqual(request.command.message["data"]["type"], kind.value)
                self.assertEqual(
                    request.command.public_reply,
                    kind == ApplicationCommandType.CHAT_INPUT,
                )

    def test_components_and_autocomplete_remain_unsupported(self):
        """Type 3・4は実行処理へ渡さず、従来どおりHTTP 400にする。"""
        for kind in (
            InteractionType.MESSAGE_COMPONENT,
            InteractionType.APPLICATION_COMMAND_AUTOCOMPLETE,
        ):
            with self.subTest(kind=kind):
                incoming = interaction(name="ping")
                incoming["type"] = kind.value
                with self.assertRaises(RequestError) as caught:
                    dispatch(incoming, self.config, self.dependencies)
                self.assertEqual(
                    (caught.exception.status, caught.exception.reason),
                    (400, "unsupported_interaction"),
                )
        self.history.assert_not_called()
        self.executor.assert_not_called()
        self.responder.acknowledge.assert_not_called()


class ArchitectureRegressionTests(ArchitectureRegressionFixture):
    def test_ping_is_acknowledged_even_when_audit_storage_is_unavailable(self):
        incoming = interaction(name="ping")
        events = []
        responder = Mock()
        responder.acknowledge.side_effect = lambda *_: events.append("acknowledged")

        def unavailable_history():
            events.append("storage")
            raise RuntimeError("unavailable")

        dependencies = InteractionDependencies(
            IntakeDependencies(prepare, unavailable_history, Mock(), responder)
        )
        with self.assertLogs(level="ERROR"):
            self.assertIsNone(
                dispatch(
                    incoming, Config(APP, b"0" * 32, frozenset({SOURCE})), dependencies
                )
            )
        self.assertEqual(events, ["acknowledged", "storage"])
        self.assertEqual(responder.acknowledge.call_args.args[1], {"type": 5})


class GatchaCommandTests(CommandFixture):
    def test_intake_defers_public_draw_without_queueing(self):
        from adapters.inbound.discord.interactions import dispatch

        request = interaction(options=[{"type": 1, "name": "draw"}])
        queue = Mock()
        with (
            patch.object(
                runtime, "settings", return_value=(SOURCE, "https://a-i-t-c.com")
            ),
            patch.object(
                runtime,
                "aws",
                return_value=(GatchaRepositories(table=MemoryTable()), queue, None),
            ),
            patch(
                "adapters.outbound.discord.transport.Discord.acknowledge",
                return_value=True,
            ) as callback,
            patch.dict(
                os.environ,
                GATCHA_QUEUE_URL="queue",
                ALLOWED_GUILD_IDS=SOURCE,
                GATCHA_SOURCE_GUILD_ID=SOURCE,
            ),
        ):
            result = dispatch(
                request,
                Config(APP, b"0" * 32, frozenset({SOURCE})),
                interaction_dependencies(),
            )
        self.assertIsNone(result)
        self.assertEqual(callback.call_args.args[1], {"type": 5})
        queue.send_message.assert_not_called()


class ParsingParserConvertsAllThreeLevelsAndNestedOptionsTests(
    InteractionTypeParsingFixture
):
    def test_parser_converts_all_three_levels_and_nested_options(self):
        parsed = parse_interaction(json.dumps(self.nested_command()).encode())
        self.assertIs(parsed["type"], InteractionType.APPLICATION_COMMAND)
        self.assertIs(parsed["data"]["type"], ApplicationCommandType.CHAT_INPUT)
        group = parsed["data"]["options"][0]
        self.assertIs(group["type"], CommandOptionType.SUB_COMMAND_GROUP)
        subcommand = group["options"][0]
        self.assertIs(subcommand["type"], CommandOptionType.SUB_COMMAND)
        self.assertIs(subcommand["options"][0]["type"], CommandOptionType.STRING)
        self.assertIs(subcommand["options"][1]["type"], CommandOptionType.INTEGER)
        self.assertIs(type(subcommand["options"][1]["value"]), int)
        self.assertEqual(parsed["data"]["resolved"]["messages"]["message"]["type"], 0)


class ParsingEachInvalidTypeIsRejectedAtItsOwnProtocolLevelTests(
    InteractionTypeParsingFixture
):
    def test_each_invalid_type_is_rejected_at_its_own_protocol_level(self):
        for value in (True, 1.0, "1", None, 0, 99):
            for level, reason in (
                ("interaction", "invalid_interaction"),
                ("command", "invalid_command"),
                ("option", "invalid_options"),
            ):
                request = self.nested_command()
                target = (
                    request
                    if level == "interaction"
                    else request["data"]
                    if level == "command"
                    else (request["data"]["options"][0]["options"][0]["options"][0])
                )
                target["type"] = value
                with (
                    self.subTest(level=level, value=value),
                    self.assertRaises(RequestError) as caught,
                ):
                    parse_interaction(json.dumps(request).encode())
                self.assertEqual(caught.exception.status, 400)
                self.assertEqual(caught.exception.reason, reason)


class ParsingMissingAndMalformedNestedOptionsAreRejectedTests(
    InteractionTypeParsingFixture
):
    def test_missing_and_malformed_nested_options_are_rejected(self):
        for value in (None, {}, ["not-an-option"], [{}]):
            request = self.nested_command()
            request["data"]["options"][0]["options"] = value
            with self.subTest(value=value), self.assertRaises(RequestError) as caught:
                parse_interaction(json.dumps(request).encode())
            self.assertEqual(caught.exception.reason, "invalid_options")


class ParsingProtocolPingAndComponentsDoNotConvertUnrelatedDataTypesTests(
    InteractionTypeParsingFixture
):
    def test_protocol_ping_and_components_do_not_convert_unrelated_data_types(self):
        self.assertEqual(
            parse_interaction(b'{"type":1}'), {"type": InteractionType.PING}
        )
        component = parse_interaction(
            b'{"type":3,"data":{"component_type":2,"type":99}}'
        )
        self.assertIs(component["type"], InteractionType.MESSAGE_COMPONENT)
        self.assertEqual(component["data"], {"component_type": 2, "type": 99})


class CommandHistoryBoundaryTests(CommandHistoryFixture):
    def test_discord_protocol_ping_and_forbidden_guild_do_not_create_command_history(
        self,
    ):
        self.assertEqual(
            command_history_dispatch({"type": 1}, self.config), {"type": 1}
        )
        request = command_history_interaction()
        request["guild_id"] = "999999999999999999"
        with self.assertRaises(RequestError):
            command_history_dispatch(request, self.config)
        self.assertEqual(self.table.items, {})
