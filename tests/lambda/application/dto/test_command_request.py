"""Tests for lambda/application/dto/command_request.py."""
from dataclasses import FrozenInstanceError
from application.dto.command_request import CommandRequest, CommandResult
from adapters.inbound.discord.history import message_identity
from tests.support.application_usecases import message
import unittest
from tests.support.dependency_rules import assert_inward_dependencies


class CommandIntakeDtoTests(unittest.TestCase):
    def test_input_repr_omits_reply_credentials(self):
        incoming = message()
        request = CommandRequest(incoming, message_identity(incoming), public_reply=True, command=None)
        self.assertNotIn("private-token", repr(request))

    def test_output_repr_omits_reply_credentials(self):
        output = CommandResult("job", "incomplete", newly_acknowledged=True)
        self.assertNotIn("private-token", repr(output))

    def test_output_is_immutable(self):
        output = CommandResult("job", "incomplete", newly_acknowledged=True)
        with self.assertRaises(FrozenInstanceError):
            output.status = "completed"


class DependencyDirectionTests(unittest.TestCase):
    def test_imports_only_inward_dependencies(self):
        assert_inward_dependencies(self, 'application/dto/command_request.py', {'adapters', 'botocore', 'boto3', 'composition'})
