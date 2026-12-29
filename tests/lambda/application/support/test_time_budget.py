"""Tests for lambda/application/support/time_budget.py."""

from application.support.time_budget import TimeBudget
from tests.support.architecture_regressions import ArchitectureRegressionFixture
from tests.support.dependency_rules import assert_inward_dependencies
import unittest


class ArchitectureRegressionTests(ArchitectureRegressionFixture):
    def test_lambda_remaining_time_reserves_room_for_persistence(self):
        budget = TimeBudget(remaining_millis=lambda: 12_000, clock=lambda: 10)
        self.assertEqual(budget.timeout(5), 2)


class DependencyDirectionTests(unittest.TestCase):
    def test_imports_only_inward_dependencies(self):
        assert_inward_dependencies(
            self,
            "application/support/time_budget.py",
            {"adapters", "botocore", "boto3", "composition"},
        )


class NestedBudgetTests(unittest.TestCase):
    def test_nested_budget_cannot_extend_outer_deadline(self):
        outer = TimeBudget(seconds=1, clock=lambda: 0)
        with outer.activate():
            inner = TimeBudget(seconds=35, clock=lambda: 0.5)
            self.assertEqual(inner.deadline, 1)
