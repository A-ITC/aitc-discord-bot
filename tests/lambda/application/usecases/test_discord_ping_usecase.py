"""Tests for lambda/application/usecases/discord_ping_usecase.py."""

import subprocess
import sys
import unittest
from tests.support.paths import LAMBDA
from tests.support.dependency_rules import assert_inward_dependencies


class UseCaseDependencyTests(unittest.TestCase):
    def test_imports_without_aws_discord_adapters_or_environment_configuration(self):
        code = (
            "import sys; sys.path.insert(0, sys.argv[1]); "
            "from application.usecases.discord_ping_usecase import DiscordPingUseCase; "
            "from dataclasses import asdict; from application.dto.discord_ping_usecase_dto import DiscordPingUseCaseInput; assert asdict(DiscordPingUseCase().execute(DiscordPingUseCaseInput())) == {'type': 1}; "
            "assert not any(name.split('.')[0] in "
            "{'boto3', 'botocore', 'cryptography', 'adapters', 'discord_bot', 'composition'} "
            "for name in sys.modules)"
        )
        subprocess.run(
            [sys.executable, "-c", code, str(LAMBDA)],
            check=True,
            capture_output=True,
            text=True,
        )


class DependencyDirectionTests(unittest.TestCase):
    def test_imports_only_inward_dependencies(self):
        assert_inward_dependencies(
            self,
            "application/usecases/discord_ping_usecase.py",
            {"adapters", "botocore", "boto3", "composition"},
        )
