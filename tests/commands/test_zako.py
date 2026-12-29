import json
from pathlib import Path
import unittest


class ZakoCommandTests(unittest.TestCase):
    def test_no_options_or_role_restrictions(self):
        path = Path(__file__).resolve().parents[2] / "commands" / "zako.json"
        definition = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(
            (definition["name"], definition["type"], definition["options"]),
            ("zako", 1, []),
        )
        self.assertIsNone(definition["default_member_permissions"])
        self.assertFalse(definition["nsfw"])
