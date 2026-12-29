"""Tests for lambda/adapters/inbound/discord/command_mapper.py."""

import copy
import unittest
from adapters.inbound.discord.command_mapper import (
    to_command,
    flatten_command_data,
    flat_command_data,
)
from domain.errors import InvalidCommand
from domain.value_objects.command import Command
from tests.support.flat_commands import (
    SOURCE as flat_commands_SOURCE,
    CHANNEL,
    FlatCommandFixture,
)
from types import SimpleNamespace
from adapters.inbound.discord.interactions import dispatch
from adapters.inbound.http.responses import RequestError
from adapters.inbound.discord.command_input import prepare
from adapters.config import Config
from tests.support.gatcha import APP, SOURCE as port_boundaries_SOURCE, interaction


class FlatCommandTests(FlatCommandFixture):
    def test_conversion_preserves_values_without_mutating_input(self):
        data = self.timer(
            [
                {"type": 3, "name": "day", "value": "not-a-weekday"},
                {"type": 4, "name": "hour", "value": 99},
            ]
        )
        before = copy.deepcopy(data)
        self.assertEqual(
            to_command(flatten_command_data(data)),
            Command("gatcha timer config", {"day": "not-a-weekday", "hour": 99}),
        )
        self.assertEqual(data, before)

    def test_zero_false_and_empty_values_are_retained(self):
        data = {
            "type": 1,
            "name": "future",
            "options": [
                {"type": 4, "name": "count", "value": 0},
                {"type": 5, "name": "enabled", "value": False},
                {"type": 3, "name": "text", "value": ""},
            ],
        }
        self.assertEqual(
            to_command(flatten_command_data(data)).options,
            {"count": 0, "enabled": False, "text": ""},
        )

    def test_all_leaf_option_types_are_validated_then_removed_without_changing_values(
        self,
    ):
        cases = [
            (3, ""),
            (4, 0),
            (5, False),
            (6, flat_commands_SOURCE),
            (7, CHANNEL),
            (8, flat_commands_SOURCE),
            (9, flat_commands_SOURCE),
            (10, 0),
            (10, 1.25),
            (11, CHANNEL),
        ]
        for option_type, value in cases:
            raw = {
                "type": 1,
                "name": "future",
                "options": [{"type": option_type, "name": "argument", "value": value}],
            }
            before = copy.deepcopy(raw)
            with self.subTest(option_type=option_type, value=value):
                flattened = flatten_command_data(raw)
                self.assertEqual(
                    flattened,
                    {"type": 1, "name": "future", "options": {"argument": value}},
                )
                self.assertIs(type(flattened["options"]["argument"]), type(value))
                self.assertEqual(flat_command_data(flattened), flattened)
                self.assertEqual(raw, before)

    def test_combined_name_can_exceed_discord_single_segment_limit(self):
        names = ("a" * 32, "b" * 32, "c" * 32)
        raw = {
            "type": 1,
            "name": names[0],
            "options": [
                {
                    "type": 2,
                    "name": names[1],
                    "options": [{"type": 1, "name": names[2]}],
                }
            ],
        }
        flattened = flatten_command_data(raw)
        self.assertEqual(len(flattened["name"]), 98)
        self.assertEqual(to_command(flattened), Command(" ".join(names), {}))

    def test_empty_options_are_always_emitted_for_slash_and_menu_commands(self):
        cases = [
            {"type": 1, "name": "ping"},
            {"type": 1, "name": "ping", "options": []},
            {"type": 1, "name": "gatcha", "options": [{"type": 1, "name": "draw"}]},
            {"type": 3, "name": "gatcha register", "target_id": CHANNEL},
            {"type": 2, "name": "future", "target_id": flat_commands_SOURCE},
        ]
        for raw in cases:
            with self.subTest(raw=raw):
                flattened = flatten_command_data(raw)
                self.assertEqual(flattened["options"], {})
                self.assertEqual(flat_command_data(flattened), flattened)
                if "target_id" in raw:
                    self.assertEqual(flattened["target_id"], raw["target_id"])

    def test_flat_wire_contract_requires_options_for_every_command_type(self):
        for kind in (1, 2, 3):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                flat_command_data({"type": kind, "name": "ping"})

    def test_flat_wire_contract_rejects_arrays_invalid_names_and_non_scalar_values(
        self,
    ):
        options = [
            None,
            [],
            "guild",
            1,
            False,
            [{"name": "guild", "value": flat_commands_SOURCE}],
            [{"name": "guild", "type": 3, "value": flat_commands_SOURCE}],
            [{"name": "timer", "options": [{"name": "remove"}]}],
            [
                {"name": "guild", "value": flat_commands_SOURCE},
                {"name": "guild", "value": CHANNEL},
            ],
            {"guild": {"type": 3, "value": flat_commands_SOURCE}},
            {"timer": {"options": [{"name": "remove"}]}},
            {"guild": None},
            {"guild": {}},
            {"guild": []},
            {"number": float("nan")},
            {"number": float("inf")},
            {"number": float("-inf")},
            {"": flat_commands_SOURCE},
            {"bad name": flat_commands_SOURCE},
            {"a" * 33: flat_commands_SOURCE},
            {1: flat_commands_SOURCE},
            {f"argument{index}": index for index in range(26)},
        ]
        for arguments in options:
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                flat_command_data(
                    {"type": 1, "name": "gatcha timer remove", "options": arguments}
                )

    def test_option_dictionary_accepts_up_to_25_arguments(self):
        arguments = {f"argument{index}": index for index in range(25)}
        raw = {
            "type": 1,
            "name": "future",
            "options": [
                {"type": 4, "name": name, "value": value}
                for name, value in arguments.items()
            ],
        }
        flattened = flatten_command_data(raw)
        self.assertEqual(flattened["options"], arguments)
        self.assertEqual(to_command(flattened).options, arguments)

    def test_application_command_type_still_distinguishes_slash_and_message_menu(self):
        from adapters.inbound.discord.command_mapper import map_command

        slash = map_command(
            {"type": 1, "name": "gatcha remove", "options": {"message_id": CHANNEL}}
        )
        menu = map_command(
            {"type": 3, "name": "gatcha remove", "target_id": CHANNEL, "options": {}}
        )
        self.assertEqual(slash.command, menu.command)
        self.assertFalse(slash.message_menu)
        self.assertTrue(menu.message_menu)

    def test_duplicate_options_are_rejected_before_dictionary_conversion(self):
        option = {"type": 3, "name": "day", "value": "MON"}
        with self.assertRaises(InvalidCommand):
            flatten_command_data(self.timer([option, {**option, "value": "SUN"}]))

    def test_ambiguous_and_extra_hierarchies_are_rejected(self):
        malformed = [
            {"type": 1, "name": "gatcha timer config"},
            {
                "type": 1,
                "name": "gatcha",
                "options": [{"type": 1, "name": "draw"}, {"type": 1, "name": "remove"}],
            },
            self.timer([{"type": 1, "name": "extra"}]),
            {
                "type": 1,
                "name": "gatcha",
                "options": [
                    {
                        "type": 2,
                        "name": "timer",
                        "options": [{"type": 2, "name": "config"}],
                    }
                ],
            },
        ]
        for data in malformed:
            with self.subTest(data=data), self.assertRaises(InvalidCommand):
                flatten_command_data(data)

    def test_message_menu_maps_target_to_message_id(self):
        self.assertEqual(
            to_command(
                {
                    "type": 3,
                    "name": "gatcha register",
                    "target_id": CHANNEL,
                    "options": {},
                }
            ),
            Command("gatcha register", {"message_id": CHANNEL}),
        )
        with self.assertRaises(InvalidCommand):
            to_command(
                {"type": 1, "name": "gatcha", "target_id": CHANNEL, "options": {}}
            )


class CommandBoundaryTests(unittest.TestCase):
    def test_missing_or_non_string_branch_names_are_rejected_as_input_errors(self):
        for option in ({"type": 1}, {"type": 1, "name": 123}):
            incoming = interaction(options=[option])
            dependencies = SimpleNamespace(intake=SimpleNamespace(prepare=prepare))
            with self.subTest(option=option), self.assertRaises(RequestError) as caught:
                dispatch(
                    incoming,
                    Config(APP, b"", frozenset({port_boundaries_SOURCE})),
                    dependencies,
                )
            self.assertEqual(caught.exception.status, 400)
