"""Shared fixtures for interaction types tests."""

import unittest


class InteractionTypeParsingFixture(unittest.TestCase):
    def nested_command(self):
        return {
            "type": 2,
            "data": {
                "type": 1,
                "name": "future",
                "options": [
                    {
                        "type": 2,
                        "name": "group",
                        "options": [
                            {
                                "type": 1,
                                "name": "run",
                                "options": [
                                    {"type": 3, "name": "text", "value": "value"},
                                    {"type": 4, "name": "count", "value": 4},
                                ],
                            }
                        ],
                    }
                ],
                "resolved": {"messages": {"message": {"type": 0}}},
            },
        }
