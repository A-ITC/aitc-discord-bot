"""Shared fixtures for member mappings tests."""

import importlib.util
import tempfile
import unittest
from pathlib import Path
from tests.support.paths import ROOT


spec = importlib.util.spec_from_file_location(
    "manage_member_mappings", ROOT / "scripts/manage-member-mappings.py"
)


manager = importlib.util.module_from_spec(spec)


spec.loader.exec_module(manager)


DISCORD_ID = "555555555555555555"


class MappingImportFixture(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.csv = Path(self.temporary.name) / "members.csv"

    def write(self, content):
        self.csv.write_text(content, encoding="utf-8-sig")

    def arguments(self):
        return [
            "--csv",
            str(self.csv),
            "--table-name",
            "master",
            "--profile",
            "test",
            "--region",
            "ap-northeast-1",
        ]
