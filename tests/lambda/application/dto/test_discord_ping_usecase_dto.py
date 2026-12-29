"""接続確認UsecaseのDTOの依存方向を検証する。"""

from tests.support.dependency_rules import assert_inward_dependencies
import unittest


class DependencyDirectionTests(unittest.TestCase):
    def test_imports_only_inward_dependencies(self):
        assert_inward_dependencies(
            self,
            "application/dto/discord_ping_usecase_dto.py",
            {"adapters", "botocore", "boto3", "composition"},
        )
