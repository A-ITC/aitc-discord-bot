"""Tests for lambda/application/services/command_planner.py."""

import copy
import json
import unittest
from adapters.inbound.discord.interactions import parse_interaction
from domain.value_objects.application_command_type import ApplicationCommandType
from adapters.shared.discord.command_option_type import CommandOptionType
from domain.services.management_authorization import ADMIN_ROLE_ID
from domain.errors import InvalidCommand
from tests.support.paths import ROOT
from tests.support.gatcha import (
    SOURCE,
    DEST,
    CHANNEL,
    NOW,
    command,
    history_key,
    interaction,
    CommandFixture,
    APP,
    job,
)
from adapters.inbound.discord.history import history_job, message_identity
from adapters.inbound.discord.command_input import prepare
from adapters.inbound.sqs.worker_input import worker_input
from adapters.config import Config
from application.dto.command_execution_dto import CommandContext
from application.services.command_planner import CommandPlanner
from domain.strategies.command_dispatcher import CommandDispatcher
from domain.strategies.ping_strategy import PingStrategy
from domain.value_objects.command import Command
from domain.value_objects.command_action import CommandAction
from tests.support.dependency_rules import assert_inward_dependencies


class GatchaCommandTests(CommandFixture):
    def test_repeated_intake_preserves_history_key_even_when_clock_advances(self):
        request = interaction(options=[{"type": 1, "name": "draw"}], guild=DEST)
        first = command(request, SOURCE, {SOURCE, DEST}, NOW)
        retry = command(request, SOURCE, {SOURCE, DEST}, NOW + 5)
        self.assertEqual(history_key(first), history_key(retry))
        self.assertEqual(first["timestamp"], (int(request["id"]) >> 22) + 1420070400000)
        other = copy.deepcopy(request)
        other["id"] = str(int(request["id"]) + 1)
        self.assertNotEqual(
            history_key(first), history_key(command(other, SOURCE, {SOURCE, DEST}, NOW))
        )

    def test_draw_is_open_to_all_allowed_guild_members(self):
        value = command(
            interaction(options=[{"type": 1, "name": "draw"}], guild=DEST),
            SOURCE,
            {SOURCE, DEST},
            NOW,
        )
        self.assertEqual(value["action"], {"command": "gatcha", "sub_command": "draw"})

    def test_management_requires_exact_role_and_source_guild(self):
        options = [
            {"type": 2, "name": "channel", "options": [{"type": 1, "name": "add"}]}
        ]
        for guild, roles in ((SOURCE, ()), (DEST, (ADMIN_ROLE_ID,))):
            with self.subTest(guild=guild), self.assertRaises(InvalidCommand):
                command(
                    interaction(options=options, guild=guild, roles=roles),
                    SOURCE,
                    {SOURCE, DEST},
                    NOW,
                )
        value = command(
            interaction(options=options, roles=(ADMIN_ROLE_ID,)),
            SOURCE,
            {SOURCE, DEST},
            NOW,
        )
        self.assertEqual(
            value["action"], {"command": "gatcha", "sub_command": "channel add"}
        )

    def test_context_commands_have_the_same_role_check(self):
        request = interaction(roles=(ADMIN_ROLE_ID,))
        request["data"] = {
            "type": 3,
            "name": "gatcha register",
            "target_id": "444444444444444444",
        }
        self.assertEqual(
            command(request, SOURCE, {SOURCE}, NOW)["action"],
            {"command": "gatcha", "sub_command": "register"},
        )
        request["member"]["roles"] = []
        with self.assertRaises(InvalidCommand):
            command(request, SOURCE, {SOURCE}, NOW)

    def test_timer_rejects_invalid_choices_and_option_types(self):
        invalid = [("day", value) for value in ("MON,FRI", "UNKNOWN", "", None, 0)]
        invalid += [
            ("hour", value) for value in (-1, 24, "09", "09:30", 9.5, True, None)
        ]
        for name, value in invalid:
            with (
                self.subTest(name=name, value=value),
                self.assertRaises(InvalidCommand),
            ):
                command(
                    self.timer_request(**{name: value}), SOURCE, {SOURCE, DEST}, NOW
                )
        request = self.timer_request()
        request["data"]["options"][0]["options"][0]["options"][-1]["type"] = 3
        with self.assertRaises(InvalidCommand):
            command(request, SOURCE, {SOURCE, DEST}, NOW)

    def test_timer_accepts_value_objects_from_the_interaction_parser(self):
        parsed = parse_interaction(json.dumps(self.timer_request()).encode())
        self.assertIs(parsed["data"]["type"], ApplicationCommandType.CHAT_INPUT)
        self.assertIs(
            parsed["data"]["options"][0]["type"], CommandOptionType.SUB_COMMAND_GROUP
        )
        result = command(parsed, SOURCE, {SOURCE, DEST}, NOW)
        self.assertEqual(result["args"]["slots"], [{"day": 0, "hour": 9}])
        self.assertEqual(
            json.loads(json.dumps(result))["action"],
            {"command": "gatcha", "sub_command": "timer config"},
        )

    def test_command_type_validation_cannot_be_bypassed_with_bools_or_floats(self):
        for value in (True, 1.0, "1", None, 99):
            for level in ("command", "group", "subcommand", "argument"):
                request = self.timer_request()
                targets = [request["data"]]
                targets.append(targets[-1]["options"][0])
                targets.append(targets[-1]["options"][0])
                targets.append(targets[-1]["options"][0])
                targets[("command", "group", "subcommand", "argument").index(level)][
                    "type"
                ] = value
                with (
                    self.subTest(level=level, value=value),
                    self.assertRaises(InvalidCommand),
                ):
                    command(request, SOURCE, {SOURCE, DEST}, NOW)

    def test_timer_requires_both_choices_and_rejects_legacy_schedule(self):
        for name in ("day", "hour"):
            request = self.timer_request()
            options = request["data"]["options"][0]["options"][0]["options"]
            options[:] = [option for option in options if option["name"] != name]
            with self.subTest(missing=name), self.assertRaises(InvalidCommand):
                command(request, SOURCE, {SOURCE, DEST}, NOW)
        request = self.timer_request()
        request["data"]["options"][0]["options"][0]["options"][2:] = [
            {"type": 3, "name": "schedule", "value": "MON@09,FRI@18"}
        ]
        with self.assertRaises(InvalidCommand):
            command(request, SOURCE, {SOURCE, DEST}, NOW)

    def test_timer_choices_still_require_source_guild_role_and_allowed_destination(
        self,
    ):
        requests = [self.timer_request() for _ in range(3)]
        requests[0]["member"]["roles"] = []
        requests[1]["guild_id"] = DEST
        requests[2]["data"]["options"][0]["options"][0]["options"][0]["value"] = (
            "999999999999999999"
        )
        for request in requests:
            with (
                self.subTest(request=request["data"]),
                self.assertRaises(InvalidCommand),
            ):
                command(request, SOURCE, {SOURCE, DEST}, NOW)


class CommandBoundaryTests(unittest.TestCase):
    def test_execution_and_audit_use_the_same_path_even_for_invalid_arguments(self):
        leaf = {
            "type": 1,
            "name": "config",
            "options": [{"type": 3, "name": "day", "value": "private-value"}],
        }
        cases = [
            {"type": 1, "name": "ping"},
            {"type": 1, "name": "gatcha", "options": [{"type": 1, "name": "draw"}]},
            {
                "type": 1,
                "name": "gatcha",
                "options": [{"type": 2, "name": "timer", "options": [leaf]}],
            },
            {"type": 3, "name": "gatcha register", "target_id": CHANNEL},
            {"type": 3, "name": "gatcha remove"},
            {"type": 2, "name": "future"},
        ]
        for data in cases:
            with self.subTest(data=data):
                incoming = {**interaction(), "data": data}
                message = prepare(
                    incoming, Config(APP, b"", frozenset({SOURCE})), now=NOW
                )
                request = worker_input(message)
                receipt = history_job(incoming)
                self.assertEqual(
                    receipt["action"],
                    {
                        "command": request.action.command,
                        "sub_command": request.action.sub_command,
                    },
                )
                self.assertEqual(message_identity(message).action, request.action)
                if request.command is not None:
                    self.assertEqual(
                        request.command.name,
                        " ".join(
                            filter(
                                None,
                                (request.action.command, request.action.sub_command),
                            )
                        ),
                    )
                self.assertNotIn("private-value", repr(request) + str(receipt))

    def test_planner_uses_normalized_command_and_action_without_reading_raw_data(self):
        wire = {**job(), "data": object(), "roles": []}
        planner = CommandPlanner(lambda _: CommandDispatcher({"ping": PingStrategy()}))
        plan = planner.execute(
            CommandContext(wire, Command("ping"), CommandAction("ping", ""))
        )
        self.assertEqual(plan.run(None), "Pong!")
        self.assertEqual(plan.job["action"], {"command": "ping", "sub_command": ""})
        self.assertNotIn("data", plan.job)


class DependencyDirectionTests(unittest.TestCase):
    def test_imports_only_inward_dependencies(self):
        assert_inward_dependencies(
            self,
            "application/services/command_planner.py",
            {"adapters", "botocore", "boto3", "composition"},
        )


class SourceSelectionTests(CommandFixture):
    def test_draw_and_timer_resolve_only_aitc_to_source_guild(self):
        for action in ("draw", "timer"):
            for server in (
                {"type": 3, "name": "server", "value": "aitc"},
                {"type": 3, "name": "server", "value": "unknown"},
                {"type": 4, "name": "server", "value": "aitc"},
            ):
                request = (
                    interaction(
                        options=[{"type": 1, "name": "draw", "options": [server]}]
                    )
                    if action == "draw"
                    else self.timer_request()
                )
                if action == "timer":
                    request["data"]["options"][0]["options"][0]["options"].append(
                        server
                    )
                with self.subTest(action=action, server=server):
                    if server["type"] == 3 and server["value"] == "aitc":
                        value = command(request, SOURCE, {SOURCE, DEST}, NOW)
                        self.assertEqual(value["source_guild_id"], SOURCE)
                        self.assertNotIn("server", value["args"])
                    else:
                        with self.assertRaises(InvalidCommand):
                            command(request, SOURCE, {SOURCE, DEST}, NOW)


class TimerChoicePlanningTests(CommandFixture):
    def test_each_defined_timer_choice_can_be_planned(self):
        definition = json.loads(
            (ROOT / "commands/gatcha.json").read_text(encoding="utf-8")
        )
        timer = next(
            group for group in definition["options"] if group["name"] == "timer"
        )
        config = next(
            action for action in timer["options"] if action["name"] == "config"
        )
        options = {option["name"]: option for option in config["options"]}
        for day_index, choice in enumerate(options["day"]["choices"]):
            for hour_choice in options["hour"]["choices"]:
                with self.subTest(day=choice["value"], hour=hour_choice["value"]):
                    result = command(
                        self.timer_request(choice["value"], hour_choice["value"]),
                        SOURCE,
                        {SOURCE, DEST},
                        NOW,
                    )
                    self.assertEqual(
                        result["action"],
                        {"command": "gatcha", "sub_command": "timer config"},
                    )
                    self.assertEqual(
                        result["args"],
                        {
                            "guild": DEST,
                            "channel": CHANNEL,
                            "slots": [{"day": day_index, "hour": hour_choice["value"]}],
                        },
                    )
