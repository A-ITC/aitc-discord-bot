"""定時コマンドUsecaseのDTOを検証する。"""

from datetime import datetime, timezone
import unittest
from application.dto.command_scheduler_usecase_dto import CommandSchedulerUseCaseInput
from tests.support.dependency_rules import assert_inward_dependencies


class CommandSchedulerUseCaseDtoTests(unittest.TestCase):
    """定時コマンドの入力日時を確認する。"""

    def test_preserves_parsed_timestamp_for_usecase(self):
        """正時以外の日時もそのままUseCaseへ渡す。"""
        stamp = datetime(2026, 12, 7, 0, 15, tzinfo=timezone.utc)
        self.assertEqual(CommandSchedulerUseCaseInput(stamp).scheduled_at, stamp)


class DependencyDirectionTests(unittest.TestCase):
    def test_imports_only_inward_dependencies(self):
        assert_inward_dependencies(
            self,
            "application/dto/command_scheduler_usecase_dto.py",
            {"adapters", "botocore", "boto3", "composition"},
        )
