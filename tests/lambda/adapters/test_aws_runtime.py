"""Tests for lambda/adapters/aws_runtime.py."""

import unittest
from unittest.mock import Mock, patch
from adapters import aws_runtime as runtime
from tests.support.fake_dynamodb import MemoryTable
from tests.support.member_mappings import DISCORD_ID
from tests.support.repositories import RepositoryFixture


class MemberMappingTests(unittest.TestCase):
    def test_master_repository_is_lazy_cached_and_uses_its_own_table(self):
        session, table = Mock(), MemoryTable()
        table.put(f"DISCORD#{DISCORD_ID}", "-", discordId=DISCORD_ID, memberId="alice")
        session.resource.return_value.Table.return_value = table
        with (
            patch.object(runtime, "_member_mappings", None),
            patch.object(runtime, "aws", return_value=(None, None, session)),
            patch.dict("os.environ", MASTER_TABLE_NAME="configured-master"),
        ):
            repository = runtime.member_mappings()
            self.assertEqual(repository.resolve(DISCORD_ID), "alice")
            self.assertIs(runtime.member_mappings(), repository)
        session.resource.return_value.Table.assert_called_once_with("configured-master")

    def test_runtime_settings_no_longer_require_lookup_api_configuration(self):
        with patch.dict(
            "os.environ",
            GATCHA_SOURCE_GUILD_ID=DISCORD_ID,
            WEB_PROFILE_BASE_URL="https://a-i-t-c.com",
            clear=True,
        ):
            self.assertEqual(runtime.settings(), (DISCORD_ID, "https://a-i-t-c.com"))


class RepositoryTests(RepositoryFixture):
    def test_runtime_builds_and_caches_repositories_for_the_configured_table(self):
        self.table.put("SOURCES|source", "channel", channel_id="channel", active=True)
        session = Mock()
        session.resource.return_value.Table.return_value = self.table
        with (
            patch.object(runtime, "_aws_clients", None),
            patch("boto3.Session", return_value=session) as create_session,
            patch.dict("os.environ", GATCHA_TABLE_NAME="configured-table"),
        ):
            repositories, queue, saved_session = runtime.aws()
            self.assertEqual(
                repositories.sources.find_by_id("source", "channel").channel_id,
                "channel",
            )
            self.assertIs(runtime.aws()[0], repositories)
            self.assertIs(saved_session, session)
            session.client.assert_not_called()
            queue.send_message(MessageBody="test")
            session.client.assert_called_once()
            session.client.return_value.send_message.assert_called_once_with(
                MessageBody="test"
            )
            session.resource.return_value.Table.assert_called_once_with(
                "configured-table"
            )
            create_session.assert_called_once_with()
