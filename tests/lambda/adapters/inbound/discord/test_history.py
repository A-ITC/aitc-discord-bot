"""Tests for lambda/adapters/inbound/discord/history.py."""

import json
from adapters.inbound.discord.history import command_action
from adapters.inbound.discord.interactions import parse_interaction
from tests.support.interaction_types import InteractionTypeParsingFixture


class CommandActionTests(InteractionTypeParsingFixture):
    def test_command_action_matches_raw_and_typed_nested_options(self):
        raw = self.nested_command()
        parsed = parse_interaction(json.dumps(raw).encode())
        self.assertEqual(
            command_action(parsed["data"]),
            {"command": "future", "sub_command": "group run"},
        )
        self.assertEqual(command_action(raw["data"]), command_action(parsed["data"]))
