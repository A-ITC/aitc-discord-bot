"""Shared fixtures for flat commands tests."""

import unittest


SOURCE = "222222222222222222"


CHANNEL = "333333333333333333"


class FlatCommandFixture(unittest.TestCase):
    def timer(self, options):
        return {
            "type": 1,
            "name": "gatcha",
            "options": [
                {
                    "type": 2,
                    "name": "timer",
                    "options": [{"type": 1, "name": "config", "options": options}],
                }
            ],
        }
