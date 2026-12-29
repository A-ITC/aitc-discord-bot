"""Tests for lambda/ports/gatcha.py."""

import ast
import unittest
from tests.support.paths import LAMBDA


class PortDependencyTests(unittest.TestCase):
    def test_imports_no_adapters_or_application(self):
        tree = ast.parse((LAMBDA / "ports/gatcha.py").read_text(encoding="utf-8"))
        self.assertFalse(
            any(
                isinstance(node, ast.ImportFrom)
                and node.module
                and node.module.startswith(("adapters", "application"))
                for node in ast.walk(tree)
            )
        )
