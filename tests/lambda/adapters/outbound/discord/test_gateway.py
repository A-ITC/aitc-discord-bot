"""Tests for lambda/adapters/outbound/discord/gateway.py."""

from datetime import datetime, timezone
import unittest
from unittest.mock import Mock
from adapters.outbound.discord.errors import DiscordError
from adapters.outbound.discord.gateway import (
    DiscordWorkReader,
    DiscordWorkPublisher,
    DiscordInteractionResponder,
)
from domain.errors import (
    ExternalOperationRejected,
    RejectionReason,
    Retryable,
    TooLarge,
    UnknownDelivery,
    WorkUnavailable,
)
from domain.value_objects.original_post import OriginalPost
from domain.value_objects.source_info import (
    ChannelInfo,
    SourceMessage,
    MemberInfo,
    PublishedMessage,
)
from tests.support.gatcha import AUTHOR, CHANNEL, SENT, SOURCE, job


class DiscordBoundaryTests(unittest.TestCase):
    def test_channel_kinds_are_normalized_before_crossing_the_port(self):
        client = Mock()
        reader = DiscordWorkReader(client)
        for kind, is_text in ((0, True), (5, True), (11, False), (2, False)):
            client.channel.return_value = {
                "id": CHANNEL,
                "guild_id": SOURCE,
                "type": kind,
                "extra": "ignored",
            }
            with self.subTest(kind=kind):
                self.assertEqual(
                    reader.channel(CHANNEL), ChannelInfo(CHANNEL, SOURCE, is_text)
                )

    def test_messages_and_members_are_normalized_in_the_adapter(self):
        client = Mock()
        client.message.return_value = {
            "id": "message",
            "channel_id": CHANNEL,
            "content": "作品",
            "attachments": [],
            "timestamp": "2026-01-01T00:00:00Z",
            "author": {"id": AUTHOR, "username": "author"},
        }
        client.guild_member.return_value = {"nick": "nickname", "roles": ["irrelevant"]}
        reader = DiscordWorkReader(client)
        message = reader.message(CHANNEL, "message")
        self.assertIsInstance(message, SourceMessage)
        self.assertIsInstance(message.post, OriginalPost)
        self.assertTrue(message.has_content)
        self.assertEqual(
            message.post.posted_at, datetime(2026, 1, 1, tzinfo=timezone.utc)
        )
        self.assertEqual(reader.guild_member(SOURCE, AUTHOR), MemberInfo("nickname"))
        client.message.return_value = {
            "id": "empty",
            "channel_id": CHANNEL,
            "content": "",
            "attachments": [],
        }
        self.assertEqual(
            reader.message(CHANNEL, "empty"), SourceMessage("empty", CHANNEL, None)
        )

    def test_only_confirmed_source_message_deletion_allows_permanent_disabling(self):
        for operation in ("channel", "message"):
            for status, code in ((403, 50013), (404, 10003), (404, 10008)):
                client = Mock()
                getattr(client, operation).side_effect = DiscordError(status, code)
                reader = DiscordWorkReader(client)
                args = (CHANNEL,) if operation == "channel" else (CHANNEL, "message")
                with (
                    self.subTest(operation=operation, status=status, code=code),
                    self.assertRaises(WorkUnavailable) as caught,
                ):
                    getattr(reader, operation)(*args)
                self.assertEqual(
                    caught.exception.deleted,
                    operation == "message" and status == 404 and code == 10008,
                )
                self.assertFalse(hasattr(caught.exception, "status"))
                self.assertFalse(hasattr(caught.exception, "code"))

    def test_optional_member_absence_does_not_hide_authentication_failure(self):
        client = Mock()
        reader = DiscordWorkReader(client)
        for status, code in ((403, 50001), (404, 10007)):
            client.guild_member.side_effect = DiscordError(status, code)
            self.assertIsNone(reader.guild_member(SOURCE, AUTHOR))
        client.guild_member.side_effect = DiscordError(401)
        with self.assertRaises(ExternalOperationRejected) as caught:
            reader.guild_member(SOURCE, AUTHOR)
        self.assertIs(caught.exception.reason, RejectionReason.AUTHENTICATION_FAILED)

    def test_post_and_response_errors_use_the_shared_rejection_contract(self):
        client = Mock()
        publisher, responder = (
            DiscordWorkPublisher(client),
            DiscordInteractionResponder(client),
        )
        for status, reason in (
            (400, RejectionReason.INVALID_REQUEST),
            (401, RejectionReason.AUTHENTICATION_FAILED),
            (403, RejectionReason.ACCESS_DENIED),
            (404, RejectionReason.NOT_FOUND),
            (405, RejectionReason.REJECTED),
        ):
            for operation, invoke in (
                ("post", publisher.post),
                ("reply", publisher.reply),
                ("reply", responder.reply),
                ("acknowledge", responder.acknowledge),
            ):
                getattr(client, operation).side_effect = DiscordError(status)
                with (
                    self.subTest(status=status, operation=operation),
                    self.assertRaises(ExternalOperationRejected) as caught,
                ):
                    invoke(job(), {})
                self.assertIs(caught.exception.reason, reason)
                self.assertFalse(hasattr(caught.exception, "status"))
        client.post.side_effect = None
        client.post.return_value = {"id": SENT, "content": "discarded"}
        self.assertEqual(publisher.post(job(), {}), PublishedMessage(SENT))
        client.reply.side_effect = None
        client.reply.return_value = {"id": SENT, "content": "discarded"}
        files = [{"filename": "work.pdf", "data": b"work"}]
        self.assertEqual(publisher.reply(job(), {}, files), PublishedMessage(SENT))
        client.reply.assert_called_with(job(), {}, files)

    def test_uncertain_retryable_and_oversized_results_keep_their_meaning(self):
        client = Mock()
        for error in (Retryable(), UnknownDelivery(), TooLarge()):
            client.post.side_effect = error
            with (
                self.subTest(error=type(error)),
                self.assertRaises(type(error)) as caught,
            ):
                DiscordWorkPublisher(client).post(job(), {})
            self.assertIs(caught.exception, error)
