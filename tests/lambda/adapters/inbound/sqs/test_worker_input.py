"""Tests for lambda/adapters/inbound/sqs/worker_input.py."""

from tests.support.worker_helpers import process
from tests.support.gatcha import job, SOURCE as architecture_regressions_SOURCE, DEST
from tests.support.architecture_regressions import ArchitectureRegressionFixture
from adapters.inbound.sqs.worker_input import worker_input
from tests.support.flat_commands import (
    SOURCE as flat_commands_SOURCE,
    CHANNEL,
    FlatCommandFixture,
)


class ArchitectureRegressionTests(ArchitectureRegressionFixture):
    def test_invalid_job_is_rejected_before_any_repository_or_discord_access(self):
        value = dict(
            job(
                "timer_config",
                guild=architecture_regressions_SOURCE,
                args={"guild": DEST},
            )
        )
        with self.assertRaises(ValueError):
            process(self.service, value)
        self.assertEqual(
            self.fixture.store.items.keys(),
            {(f"SOURCES|{architecture_regressions_SOURCE}", value["channel_id"])},
        )
        self.discord.assert_not_called()


class FlatCommandTests(FlatCommandFixture):
    def test_messages_without_kind_are_rejected(self):
        job = {
            "id": "legacy",
            "guild_id": flat_commands_SOURCE,
            "channel_id": CHANNEL,
            "source_guild_id": flat_commands_SOURCE,
            "timestamp": 0,
            "created_at": 0,
            "deadline": 300,
            "token": "private-token",
            "application_id": "111111111111111111",
            "action": {"command": "gatcha", "sub_command": "timer config"},
            "args": {
                "guild": flat_commands_SOURCE,
                "channel": CHANNEL,
                "slots": [{"day": 0, "hour": 9}],
            },
        }
        for operation in ("draw", "channel add", "timer config", "auto"):
            with self.subTest(operation=operation), self.assertRaises(ValueError):
                worker_input(
                    {**job, "action": {"command": "gatcha", "sub_command": operation}}
                )

    def test_scheduled_messages_require_the_current_envelope_and_no_reply_fields(self):
        scheduled = {
            "kind": "scheduled",
            "id": "hourly",
            "guild_id": flat_commands_SOURCE,
            "channel_id": CHANNEL,
            "source_guild_id": flat_commands_SOURCE,
            "timestamp": 0,
            "created_at": 0,
            "deadline": 300,
            "timer_version": "v1",
            "action": {"command": "gatcha", "sub_command": "auto"},
        }
        self.assertEqual(worker_input(scheduled).job, scheduled)
        invalid = [
            {key: value for key, value in scheduled.items() if key != name}
            for name in ("kind", "timer_version")
        ]
        invalid += [
            {**scheduled, **change}
            for change in (
                {"version": True},
                {"version": 2},
                {"kind": "other"},
                {"deadline": True},
                {"deadline": 301},
                {"created_at": -1},
                {"token": "private"},
                {"application_id": "111111111111111111"},
                {"args": {}},
                {"action": {"command": "gatcha", "sub_command": "draw"}},
            )
        ]
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(ValueError):
                worker_input(value)
