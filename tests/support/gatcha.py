"""Shared fixtures for gatcha tests."""

import unittest
from unittest.mock import Mock
from tests.support.worker_helpers import ExecutionFixture
from adapters.config import Config
from adapters.inbound.http.responses import RequestError
from domain.services.management_authorization import ADMIN_ROLE_ID
from domain.errors import InvalidCommand
from composition import build_service as Service
from adapters.outbound.dynamodb import GatchaRepositories
from tests.support.fake_dynamodb import MemoryTable


SOURCE = "222222222222222222"


DEST = "222222222222222223"


CHANNEL = "333333333333333333"


APP = "111111111111111111"


AUTHOR = "555555555555555555"


SENT = "666666666666666666"


NOW = 1000000


ORIGINAL_URL = f"https://discord.com/channels/{SOURCE}/{CHANNEL}/444444444444444444"


def command(request, source_guild, allowed_guilds, now):
    """Exercise leaf validation through the production strategy graph without I/O."""
    from composition import command_dispatcher
    from adapters.inbound.discord.command_input import prepare
    from application.dto.command_execution_dto import CommandContext
    from application.services.command_planner import CommandPlanner
    from adapters.inbound.discord.command_mapper import to_command, command_action

    try:
        message = prepare(
            request,
            Config(request["application_id"], b"", frozenset(allowed_guilds)),
            now=now,
        )
        prepared = (
            CommandPlanner(
                lambda _: command_dispatcher(
                    None, None, None, source_guild, allowed_guilds
                )
            )
            .execute(
                CommandContext(
                    message,
                    to_command(message["data"]),
                    command_action(message["data"]),
                    message_menu=message["data"]["type"] == 3,
                )
            )
            .job
        )
        return ExecutionFixture(
            {
                key: value
                for key, value in prepared.items()
                if key not in ("kind", "data", "roles")
            }
        )
    except (ValueError, RecursionError, RequestError):
        raise InvalidCommand("コマンド引数が不正です。") from None


def history_partition(guild, source_guild, mode):
    return f"GATCHA_HISTORY|{guild}|{source_guild}|{mode}"


def posting_item(message_id, *, guild=DEST, source=SOURCE):
    return {
        "job_id": "old",
        "timestamp": 0,
        "guild_id": guild,
        "channel_id": CHANNEL,
        "source_guild_id": source,
        "mode": "MANUAL",
        "message_id": message_id,
        "status": "SUCCESS",
    }


def history_key(job):
    action = job["action"]["sub_command"]
    pk = (
        history_partition(
            job["guild_id"],
            job["source_guild_id"],
            "AUTO" if action == "auto" else "MANUAL",
        )
        if action in ("draw", "auto")
        else f"SLASH_COMMANDS_HISTORY|{job['guild_id']}"
    )
    return {"PK": pk, "SK": f"{job['timestamp']:016d}|{job['id']}"}


def interaction(name="gatcha", options=None, *, guild=SOURCE, roles=()):
    return {
        "id": "777777777777777777",
        "type": 2,
        "application_id": APP,
        "guild_id": guild,
        "channel_id": CHANNEL,
        "token": "test-token",
        "member": {"roles": list(roles)},
        "data": {"type": 1, "name": name, "options": options or []},
    }


def job(action="draw", job_id="job1", guild=DEST, **extra):
    value = {
        "id": job_id,
        "action": {"command": "gatcha", "sub_command": action.replace("_", " ")},
        "guild_id": guild,
        "channel_id": CHANNEL,
        "source_guild_id": SOURCE,
        "timestamp": NOW * 1000,
        "created_at": NOW,
        "deadline": NOW + 300,
        "args": {},
        "token": "test-token",
        "application_id": APP,
        **extra,
    }
    if action == "auto":
        value.pop("token", None)
        value.pop("application_id", None)
        value.pop("args", None)
        value.update(kind="scheduled")
    if value["deadline"] < value["created_at"]:
        value["created_at"] = value["deadline"]
    return value if action == "auto" else ExecutionFixture(value)


def add_work(store, i=0, *, source=SOURCE, channel=CHANNEL, active=True):
    message_id = str(444444444444444440 + i)
    store.put(
        f"WORKS|{source}",
        f"{channel}|{message_id}",
        message_id=message_id,
        channel_id=channel,
        active=active,
    )
    return message_id


class CommandFixture(unittest.TestCase):
    def timer_request(self, day="MON", hour=9):
        options = [
            {"type": 3, "name": "guild", "value": DEST},
            {"type": 3, "name": "channel", "value": CHANNEL},
            {"type": 3, "name": "day", "value": day},
            {"type": 4, "name": "hour", "value": hour},
        ]
        return interaction(
            options=[
                {
                    "type": 2,
                    "name": "timer",
                    "options": [{"type": 1, "name": "config", "options": options}],
                }
            ],
            roles=(ADMIN_ROLE_ID,),
        )


class DeliveryFixture(unittest.TestCase):
    def setUp(self):
        self.store = MemoryTable()
        self.repositories = GatchaRepositories(table=self.store)
        self.store.put(f"SOURCES|{SOURCE}", CHANNEL, channel_id=CHANNEL, active=True)
        self.discord, self.lookup = Mock(), Mock()
        self.discord.channel.side_effect = lambda channel: {
            "id": channel,
            "guild_id": SOURCE,
            "type": 0,
        }
        self.discord.message.side_effect = lambda channel, message: {
            "id": message,
            "channel_id": channel,
            "content": "最新の作品本文",
            "attachments": [],
            "timestamp": "2026-01-01T00:00:00Z",
            "author": {"id": AUTHOR, "username": "alice", "avatar": None},
        }
        self.discord.guild_member.return_value = None
        self.discord.attachments.return_value = []
        self.discord.reply.return_value = self.discord.post.return_value = {"id": SENT}
        self.lookup.resolve.return_value = "alice"
        self.service = Service(
            self.repositories,
            self.discord,
            self.lookup,
            SOURCE,
            {SOURCE, DEST},
            "https://a-i-t-c.com",
            clock=lambda: NOW,
            choose_work=lambda values: values[0],
        )

    def state(self, identifier="job1"):
        records = [
            value
            for value in self.store.items.values()
            if value.get("job_id") == identifier
            and (
                value["PK"].startswith("GATCHA_HISTORY|")
                or value["action"]["sub_command"] != "draw"
            )
        ]
        self.assertEqual(len(records), 1)
        self.assertFalse(any(pk.startswith("JOB#") for pk, _ in self.store.items))
        return records[0]["status"]

    def history(self, mode="MANUAL", guild=DEST, source=SOURCE):
        return self.store.query_items(
            history_partition(guild, source, mode), latest=10, status="SUCCESS"
        )

    def timer(self, version="v1"):
        self.store.put(
            "TIMERS",
            f"GUILD#{DEST}",
            guild_id=DEST,
            channel_id=CHANNEL,
            source_guild_id=SOURCE,
            version=version,
            slots=[{"day": 0, "hour": 9}],
        )
