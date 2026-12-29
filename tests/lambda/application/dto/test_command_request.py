"""Tests for lambda/application/dto/command_request.py."""

from application.dto.command_request import CommandRequest
from adapters.inbound.discord.history import message_identity
from tests.support.application_usecases import message
import unittest
from tests.support.dependency_rules import assert_inward_dependencies


class CommandIntakeDtoTests(unittest.TestCase):
    def test_input_repr_omits_reply_credentials(self):
        incoming = message()
        request = CommandRequest(
            incoming, message_identity(incoming), public_reply=True, command=None
        )
        self.assertNotIn("private-token", repr(request))


class DependencyDirectionTests(unittest.TestCase):
    def test_imports_only_inward_dependencies(self):
        assert_inward_dependencies(
            self,
            "application/dto/command_request.py",
            {"adapters", "botocore", "boto3", "composition"},
        )
