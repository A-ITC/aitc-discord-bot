"""Tests for lambda/adapters/inbound/sqs/messages.py."""

from adapters.config import Config
from adapters.inbound.discord.command_input import prepare, decode_message
from adapters.inbound.sqs.worker_input import worker_input
from adapters.inbound.sqs.scheduled_message import decode_scheduled_message
from tests.support.gatcha import interaction, job, SOURCE, APP, NOW
from tests.support.architecture_regressions import ArchitectureRegressionFixture
from tests.support.command_strategies import CommandStrategyFixture


class ArchitectureRegressionTests(ArchitectureRegressionFixture):
    def test_queue_validation_rejects_bools_missing_credentials_and_automatic_tokens(
        self,
    ):
        for changes in ({"deadline": True}, {"created_at": -1}, {"token": None}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                message = prepare(
                    interaction(name="ping"),
                    Config(APP, b"0" * 32, frozenset({SOURCE})),
                    now=NOW,
                )
                worker_input({**message, **changes})
        automatic = job("auto", timer_version="v1")
        with self.assertRaises(ValueError):
            decode_scheduled_message({**automatic, "token": "private"})


class CommandStrategyTests(CommandStrategyFixture):
    def test_envelope_extracts_minimal_fields_and_rejects_invalid_fields_types_and_times(
        self,
    ):
        request = interaction(name="ping")
        request["member"]["user"] = {"username": "private-user"}
        request["data"]["resolved"] = {
            "messages": {"id": {"content": "private-content"}}
        }
        message = self.message(request)
        self.assertNotIn("private-", str(message))
        invalid = [
            {"version": True},
            {"version": 2},
            {"kind": "other"},
            {"roles": "admin"},
            {"deadline": NOW + 841},
            {"deadline": True},
            {"timestamp": 1},
            {"token": "bad/token"},
            {"source_guild_id": SOURCE},
            {"data": {"type": True, "name": "ping", "options": {}}},
            {
                "data": {
                    "type": 1,
                    "name": "ping",
                    "options": [{"type": True, "name": "bad"}],
                }
            },
        ]
        for change in invalid:
            with self.subTest(change=change), self.assertRaises(ValueError):
                decode_message({**message, **change})
