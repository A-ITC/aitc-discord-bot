"""Tests for lambda/adapters/inbound/discord/interaction_types.py."""

import copy
import json
from adapters.inbound.discord.interaction_types import interaction_types
from tests.support.interaction_types import InteractionTypeParsingFixture


class InteractionTypeParsingTests(InteractionTypeParsingFixture):
    def test_conversion_is_idempotent_and_keeps_original_wire_data_unchanged(self):
        raw = self.nested_command()
        before = copy.deepcopy(raw)
        parsed = interaction_types(raw)
        self.assertEqual(interaction_types(parsed), parsed)
        self.assertEqual(raw, before)
        self.assertEqual(json.loads(json.dumps(raw)), before)
        self.assertIs(type(raw["data"]["options"][0]["type"]), int)
