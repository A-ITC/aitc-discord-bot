"""Shared fixtures for command migration tests."""

import importlib.util
from tests.support.paths import ROOT


spec = importlib.util.spec_from_file_location(
    "command_migration", ROOT / "scripts/prepare-command-migration.py"
)


migration = importlib.util.module_from_spec(spec)


spec.loader.exec_module(migration)
