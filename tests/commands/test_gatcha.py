"""Tests for commands/gatcha.json."""

import json
import unittest
from tests.support.paths import ROOT


class DrawDefinitionTests(unittest.TestCase):
    def test_draw_offers_only_aitc_as_source(self):
        definition = json.loads(
            (ROOT / "commands/gatcha.json").read_text(encoding="utf-8")
        )
        draw = next(
            option for option in definition["options"] if option["name"] == "draw"
        )
        self.assertEqual(
            draw["options"][0]["choices"], [{"name": "AITC", "value": "aitc"}]
        )


class TimerDefinitionTests(unittest.TestCase):
    def test_timer_choices_cover_each_weekday_and_whole_hour(self):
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
        self.assertEqual(set(options), {"guild", "channel", "day", "hour", "server"})
        self.assertTrue(
            all(
                options[name]["required"]
                for name in ("guild", "channel", "day", "hour")
            )
        )
        self.assertEqual(
            options["server"]["choices"], [{"name": "AITC", "value": "aitc"}]
        )
        self.assertFalse(options["server"].get("required", False))
        self.assertEqual(options["day"]["type"], 3)
        self.assertEqual(options["hour"]["type"], 4)
        self.assertEqual(
            options["day"]["choices"],
            [
                {"name": label, "value": day}
                for label, day in zip(
                    ["月曜", "火曜", "水曜", "木曜", "金曜", "土曜", "日曜"],
                    ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"],
                )
            ],
        )
        self.assertEqual(
            options["hour"]["choices"],
            [{"name": f"{hour:02d}:00", "value": hour} for hour in range(24)],
        )
