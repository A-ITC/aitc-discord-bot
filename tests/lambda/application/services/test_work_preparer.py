"""Tests for lambda/application/services/work_preparer.py."""

from datetime import datetime, timezone
from unittest.mock import Mock
from application.services.work_preparer import WorkPreparer
from application.support.time_budget import TimeBudget
from domain.entities.work import Work
from domain.value_objects.original_post import OriginalPost
from domain.value_objects.source_info import ChannelInfo, SourceMessage, MemberInfo
from ports.gatcha import WorkReader
from tests.support.gatcha import AUTHOR, CHANNEL, SOURCE
from tests.support.port_boundaries import ConsumerContractFixture
from tests.support.dependency_rules import assert_inward_dependencies
import unittest


class ConsumerContractTests(ConsumerContractFixture):
    def test_work_preparation_accepts_only_normalized_source_information(self):
        post = OriginalPost(
            AUTHOR,
            "author",
            None,
            None,
            "作品",
            datetime(2026, 1, 1, tzinfo=timezone.utc),
            (),
        )
        reader = Mock(spec_set=WorkReader)
        reader.channel.return_value = ChannelInfo(CHANNEL, SOURCE, True)
        message_id = "444444444444444444"
        reader.message.return_value = SourceMessage(message_id, CHANNEL, post)
        reader.guild_member.return_value = MemberInfo("nickname")
        reader.attachments.return_value = []
        renderer, lookup = Mock(return_value={"rendered": True}), Mock()
        lookup.resolve.return_value = None
        preparer = WorkPreparer(
            reader, lookup, "https://example.com", renderer=renderer
        )
        prepared = preparer.prepare(
            Work(CHANNEL, message_id, True), SOURCE, TimeBudget()
        )
        self.assertEqual(prepared.payload, {"rendered": True})
        self.assertIs(renderer.call_args.args[0], post)
        self.assertEqual(renderer.call_args.kwargs["nickname"], "nickname")


class DependencyDirectionTests(unittest.TestCase):
    def test_imports_only_inward_dependencies(self):
        assert_inward_dependencies(
            self,
            "application/services/work_preparer.py",
            {"adapters", "botocore", "boto3", "composition"},
        )
