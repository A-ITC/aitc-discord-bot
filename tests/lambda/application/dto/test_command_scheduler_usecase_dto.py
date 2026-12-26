"""定時コマンドUsecaseのDTOを検証する。"""
from datetime import datetime, timezone
import unittest
from application.dto.command_scheduler_usecase_dto import CommandSchedulerUseCaseInput
from tests.support.dependency_rules import assert_inward_dependencies


class CommandSchedulerUseCaseDtoTests(unittest.TestCase):
    """定時コマンドの入力日時の制約を確認する。"""

    def test_rejects_naive_or_non_hourly_input(self):
        stamp = datetime(2026, 12, 7, tzinfo=timezone.utc)
        for value in (stamp.replace(tzinfo=None), stamp.replace(minute=1),
                      stamp.replace(second=1), stamp.replace(microsecond=1)):
            with self.subTest(stamp=value), self.assertRaises(ValueError):
                CommandSchedulerUseCaseInput(value)


class DependencyDirectionTests(unittest.TestCase):
    def test_imports_only_inward_dependencies(self):
        assert_inward_dependencies(self, 'application/dto/command_scheduler_usecase_dto.py', {'adapters', 'botocore', 'boto3', 'composition'})
