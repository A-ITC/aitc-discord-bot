"""Tests for lambda/domain/services/gatcha_rules.py."""

from domain.services.gatcha_rules import candidates
from domain.entities.work import Work
from tests.support.gatcha import CHANNEL, CommandFixture
from tests.support.dependency_rules import assert_inward_dependencies
import unittest


class GatchaCommandTests(CommandFixture):
    def test_history_threshold_is_ten_and_disabled_channels_do_not_count(self):
        works = [
            Work(message_id=str(i), channel_id=CHANNEL, active=True) for i in range(11)
        ]
        recent = [str(i) for i in range(10)]
        self.assertEqual(len(candidates(works[:10], {CHANNEL}, recent)), 10)
        self.assertEqual(
            [w.message_id for w in candidates(works, {CHANNEL}, recent)], ["10"]
        )
        self.assertEqual(candidates(works, set(), recent), [])


class DependencyDirectionTests(unittest.TestCase):
    def test_imports_only_inward_dependencies(self):
        assert_inward_dependencies(
            self,
            "domain/services/gatcha_rules.py",
            {"botocore", "boto3", "composition", "adapters", "application"},
        )
