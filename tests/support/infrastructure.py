"""Shared fixtures for infrastructure tests."""

import unittest
from cfnlint.decode import decode
from tests.support.paths import ROOT


class InfrastructureFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application, errors = decode(str(ROOT / "template.yaml"))
        if errors:
            raise AssertionError(errors)
        cls.stateful, errors = decode(str(ROOT / "stateful.template.yaml"))
        if errors:
            raise AssertionError(errors)
