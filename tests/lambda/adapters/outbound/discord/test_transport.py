"""Tests for lambda/adapters/outbound/discord/transport.py."""

from unittest.mock import Mock, patch
from application.support.time_budget import TimeBudget
from domain.errors import Retryable, UnknownDelivery, TooLarge, WorkUnavailable
from adapters.outbound.discord.errors import DiscordError
from adapters.outbound.discord.transport import request, Discord, MAX_UPLOAD
from tests.support.architecture_regressions import ArchitectureRegressionFixture
import json
import logging
import traceback
import unittest
from types import SimpleNamespace
from adapters.outbound.discord import transport
from tests.support.gatcha import CHANNEL, job, SOURCE, AUTHOR, ORIGINAL_URL
from tests.support.diagnostics import JOB
from adapters.shared.discord.command_option_type import CommandOptionType
from adapters.shared.discord.component_type import ComponentType
from adapters.outbound.discord.models import original_post
from adapters.outbound.discord.presenters.gatcha_result import (
    build_gatcha_result_payload,
)
from tests.support.gatcha_components_v2 import CDN, attachment, message
from tests.support.gatcha_errors import DiscordFailureFixture


class ArchitectureRegressionTests(ArchitectureRegressionFixture):
    def test_slow_stream_is_stopped_and_write_result_is_marked_unknown(self):
        for writing, error in ((False, Retryable), (True, UnknownDelivery)):
            elapsed = [0.0]
            response = Mock(status=200)

            def chunk(_):
                elapsed[0] += 0.6
                return b"part"

            response.read1.side_effect = chunk
            connection = Mock()
            connection.getresponse.return_value = response
            budget = TimeBudget(seconds=1, clock=lambda: elapsed[0])
            with (
                self.subTest(writing=writing),
                patch(
                    "adapters.outbound.discord.transport.HTTPSConnection",
                    return_value=connection,
                ),
            ):
                with self.assertRaises(error), budget.activate():
                    request(
                        "discord.com",
                        "POST" if writing else "GET",
                        "/test",
                        {},
                        writing=writing,
                    )
            self.assertEqual(response.read1.call_count, 2)
            connection.close.assert_called_once()


class DiscordLoggingTests(unittest.TestCase):
    def test_http_failures_include_operation_extra_and_exception_trace(self):
        for status, body, error in (
            (429, b'{"retry_after":2.5}', Retryable),
            (503, b"{}", UnknownDelivery),
            (200, b"[1]", UnknownDelivery),
        ):
            with (
                self.subTest(status=status),
                patch.object(transport, "request", return_value=(status, body)),
                self.assertLogs(level="WARNING") as captured,
                self.assertRaises(error),
            ):
                transport.Discord("test-token").post(job(), {"content": "example work"})
            record = captured.records[0]
            self.assertEqual(
                (record.operation, record.method, record.http_status),
                ("public_post", "POST", status),
            )
            self.assertIs(record.exc_info[0], error)
            self.assertIn("Traceback", captured.output[0])
            if status == 429:
                self.assertEqual(record.retry_after_seconds, 2.5)

    def test_response_metadata_cannot_copy_provider_text_into_logs(self):
        with (
            patch.object(
                transport,
                "request",
                return_value=(
                    429,
                    b'{"code":"custom-code","retry_after":"custom-wait"}',
                ),
            ),
            self.assertLogs(level="WARNING") as captured,
            self.assertRaises(Retryable),
        ):
            transport.Discord("test-token").channel(CHANNEL)
        record = captured.records[0]
        self.assertEqual(record.operation, "channel_fetch")
        self.assertIsNone(record.discord_code)
        self.assertFalse(hasattr(record, "retry_after_seconds"))

    def test_network_failure_keeps_underlying_type_and_location_without_provider_text(
        self,
    ):
        connection = Mock()
        connection.request.side_effect = OSError("example connection failure")
        with (
            patch.object(transport, "HTTPSConnection", return_value=connection),
            self.assertLogs(level="WARNING") as captured,
            self.assertRaises(Retryable),
        ):
            transport.Discord("test-token").message(CHANNEL, JOB)
        self.assertNotIn("example connection failure", captured.output[0])
        self.assertIn("discord_request_failed (OSError)", captured.output[0])
        self.assertIn("connection.request", captured.output[0])
        self.assertIn("Retryable: read_transport", captured.output[0])

    def test_unexpected_failure_is_safe_when_a_caller_logs_the_rethrown_exception(self):
        secret = "synthetic-bot-token"
        failure = TypeError(secret)
        failure.add_note(secret)
        with (
            patch.object(transport, "request", side_effect=failure),
            self.assertLogs(level="ERROR") as captured,
        ):
            try:
                transport.Discord(secret).post(job(), {"content": "example"})
            except TypeError as error:
                logging.getLogger(__name__).exception("Caller logged the failure")
                self.assertNotIn(secret, "".join(traceback.format_exception(error)))
            else:
                self.fail("Expected the transport failure to propagate")
        self.assertEqual(len(captured.records), 2)
        self.assertNotIn(secret, "\n".join(captured.output))

    def test_attachment_failure_does_not_expose_signed_url_or_nested_credentials(self):
        secret = "synthetic-signed-query"
        url = f"https://cdn.discordapp.com/attachments/{CHANNEL}/{JOB}/example.mp3?token={secret}"
        post = SimpleNamespace(
            attachments=[SimpleNamespace(url=url, is_gallery=False, size=1)]
        )
        failure = OSError(url)
        failure.__context__ = ValueError(secret)
        with (
            patch.object(transport, "request", side_effect=failure),
            self.assertLogs(level="WARNING") as captured,
        ):
            try:
                transport.Discord("test-token").attachments(post)
            except RuntimeError:
                logging.getLogger(__name__).exception(
                    "Caller logged the attachment failure"
                )
            else:
                self.fail("Expected the attachment failure to propagate")
        self.assertNotIn(secret, "\n".join(captured.output))
        self.assertNotIn("cdn.discordapp.com", "\n".join(captured.output))

    def test_sensitive_provider_metadata_is_omitted_from_json_log_fields(self):
        secret = "synthetic-interaction-token"
        for delay in (
            secret,
            {"token": secret},
            True,
            -1,
            float("inf"),
            float("nan"),
            10**1000,
        ):
            body = json.dumps(
                {"code": {"token": secret}, "retry_after": delay}
            ).encode()
            with (
                self.subTest(delay=repr(delay)),
                patch.object(transport, "request", return_value=(429, body)),
                self.assertLogs(level="WARNING") as captured,
                self.assertRaises(Retryable),
            ):
                transport.Discord("test-token").reply(job(), {"content": "example"})
            self.assertNotIn(
                secret, repr([vars(record) for record in captured.records])
            )
            self.assertFalse(hasattr(captured.records[0], "retry_after_seconds"))


class GatchaProtocolTests(unittest.TestCase):
    def test_guild_and_current_user_use_fixed_endpoints_and_log_operations(self):
        """サーバー情報とBotのユーザー情報の取得先とログを確認する。"""
        client = Discord("bot-token")
        for operation, args, path, log_operation in (
            (client.guild, (SOURCE,), f"/api/v10/guilds/{SOURCE}", "guild_fetch"),
            (client.current_user, (), "/api/v10/users/@me", "current_user_fetch"),
        ):
            with (
                self.subTest(operation=log_operation),
                patch.object(
                    transport, "request", return_value=(403, b"{}")
                ) as network,
                self.assertLogs(level="WARNING") as captured,
                self.assertRaises(DiscordError),
            ):
                operation(*args)
            self.assertEqual(network.call_args.args[1:3], ("GET", path))
            self.assertEqual(captured.records[0].operation, log_operation)

    def test_guild_member_preserves_nickname_and_propagates_failures(self):
        """ニックネームを返し、取得拒否や一時障害を呼び出し側へ伝える。"""
        client = Discord("bot-token")
        for body, expected in (
            (b'{"nick":"guild nickname"}', {"nick": "guild nickname"}),
            (b'{"nick":null}', {"nick": None}),
        ):
            with (
                self.subTest(body=body),
                patch(
                    "adapters.outbound.discord.transport.request",
                    return_value=(200, body),
                ) as network,
            ):
                self.assertEqual(client.guild_member(SOURCE, AUTHOR), expected)
                self.assertEqual(
                    network.call_args.args[1:3],
                    ("GET", f"/api/v10/guilds/{SOURCE}/members/{AUTHOR}"),
                )
                self.assertEqual(
                    network.call_args.args[3]["Authorization"], "Bot bot-token"
                )
        for status, body, error_type in (
            (429, b"{}", Retryable),
            (503, b"{}", Retryable),
            (403, b'{"code":50001}', DiscordError),
            (404, b'{"code":10007}', DiscordError),
        ):
            with (
                self.subTest(status=status),
                patch(
                    "adapters.outbound.discord.transport.request",
                    return_value=(status, body),
                ),
                self.assertRaises(error_type),
            ):
                client.guild_member(SOURCE, AUTHOR)

    def test_transport_distinguishes_uncertain_writes_and_retryable_reads(self):
        client = Discord("private-token")
        with patch(
            "adapters.outbound.discord.transport.request", return_value=(503, b"{}")
        ):
            with self.assertRaises(UnknownDelivery):
                client.post(job(), {"content": "work"})
            with self.assertRaises(Retryable):
                client.message(CHANNEL, JOB)

    def test_webhook_multipart_contains_real_files_without_bot_authorization(self):
        file = {"filename": "audio.mp3", "data": b"audio-data"}
        with patch(
            "adapters.outbound.discord.transport.request",
            return_value=(200, b'{"id":"123"}'),
        ) as network:
            Discord("private-bot-token").reply(
                job(), {"flags": 32768, "components": []}, [file]
            )
        headers, body = network.call_args.args[3:5]
        self.assertNotIn("Authorization", headers)
        self.assertIn(b"audio-data", body)
        self.assertIn(b"files[0]", body)
        self.assertIn(b'"filename": "audio.mp3"', body)

    def test_component_types_are_integers_in_json_and_multipart_requests(self):
        message = {
            "author": {"id": AUTHOR, "username": "alice"},
            "content": "作品本文",
            "timestamp": "2026-01-01T00:00:00Z",
        }
        attachments = [
            {
                "filename": "image.png",
                "gallery": True,
                "spoiler": False,
                "data": b"image-data",
            },
            {
                "filename": "clip.mp4",
                "gallery": True,
                "spoiler": False,
                "data": b"video-data",
            },
            {
                "filename": "audio.mp3",
                "gallery": False,
                "spoiler": True,
                "data": b"audio-data",
            },
        ]
        for files in ([], attachments):
            with self.subTest(attachments=bool(files)):
                outgoing = build_gatcha_result_payload(
                    original_post(message),
                    "https://a-i-t-c.com",
                    "alice",
                    source_url=ORIGINAL_URL,
                )
                with patch(
                    "adapters.outbound.discord.transport.request",
                    return_value=(200, b'{"id":"123"}'),
                ) as network:
                    Discord("private-bot-token").reply(job(), outgoing, files)
                headers, body = network.call_args.args[3:5]
                if files:
                    self.assertTrue(
                        headers["Content-Type"].startswith("multipart/form-data;")
                    )
                    encoded = body.split(b"\r\n\r\n", 1)[1].split(b"\r\n--", 1)[0]
                    self.assertIn(b"video-data", body)
                else:
                    self.assertEqual(headers["Content-Type"], "application/json")
                    encoded = body
                sent = json.loads(encoded)
                types = []

                def collect(component):
                    self.assertIs(type(component["type"]), int)
                    types.append(component["type"])
                    for child in component.get("components", []):
                        collect(child)
                    if "accessory" in component:
                        collect(component["accessory"])

                collect(sent["components"][0])
                self.assertEqual(set(types), {2, 9, 10, 11, 14, 17})
                self.assertEqual(sent["flags"], 32768)
                self.assertEqual(sent["allowed_mentions"], {"parse": []})
                self.assertIs(
                    outgoing["components"][0]["type"], ComponentType.CONTAINER
                )

    def test_transport_does_not_serialize_unrelated_type_value_objects_as_components(
        self,
    ):
        with (
            patch("adapters.outbound.discord.transport.request") as network,
            self.assertRaises(TypeError),
        ):
            Discord("private-token").reply(
                job(), {"components": [{"type": CommandOptionType.SUB_COMMAND}]}
            )
        network.assert_not_called()


class AttachmentTests(unittest.TestCase):
    def test_large_images_and_videos_are_not_downloaded_or_limited_by_upload_size(self):
        post = original_post(
            message(
                attachments=[
                    attachment(size=100_000_000),
                    attachment("clip.mp4", "video/mp4", size=200_000_000),
                ]
            )
        )
        with patch("adapters.outbound.discord.transport.request") as network:
            self.assertEqual(
                Discord("bot-token").attachments(post, per_file_limit=1), []
            )
        network.assert_not_called()

    def test_only_other_files_are_downloaded_without_auth_and_with_signed_query(self):
        items = [
            attachment(),
            attachment("clip.mp4", "video/mp4"),
            attachment(
                "manual.pdf",
                "application/pdf",
                url=CDN + "manual.pdf?ex=123&hm=private-signature",
            ),
            attachment("SPOILER_song.mp3", "audio/mpeg"),
        ]
        with patch(
            "adapters.outbound.discord.transport.request",
            side_effect=[(200, b"pdf-data"), (200, b"audio-data")],
        ) as network:
            files = Discord("bot-token").attachments(
                original_post(message(attachments=items))
            )
        self.assertEqual(network.call_count, 2)
        for call in network.call_args_list:
            self.assertEqual(call.args[0], "cdn.discordapp.com")
            self.assertEqual(call.args[1], "GET")
            self.assertEqual(call.args[3], {})
        self.assertTrue(
            network.call_args_list[0].args[2].endswith("?ex=123&hm=private-signature")
        )
        self.assertEqual(
            [file["filename"] for file in files], ["2-manual.pdf", "3-SPOILER_song.mp3"]
        )
        self.assertEqual([file["data"] for file in files], [b"pdf-data", b"audio-data"])
        self.assertTrue(files[1]["spoiler"])

    def test_untrusted_urls_are_rejected_before_any_network_call(self):
        for url in (
            "http://cdn.discordapp.com/attachments/a",
            "https://evil.example/file.pdf",
            CDN.replace("cdn.discordapp.com", "user:password@cdn.discordapp.com")
            + "file.pdf",
            CDN.replace("cdn.discordapp.com", "cdn.discordapp.com.evil.example")
            + "file.pdf",
            CDN + "file.pdf#fragment",
            "https://cdn.discordapp.com:invalid/file.pdf",
        ):
            with (
                self.subTest(url=url),
                patch("adapters.outbound.discord.transport.request") as network,
            ):
                post = original_post(
                    message(
                        attachments=[attachment("file.pdf", "application/pdf", url=url)]
                    )
                )
                with self.assertRaises(Retryable):
                    Discord("bot-token").attachments(post)
                network.assert_not_called()

    def test_large_nonmedia_files_are_rejected_before_download(self):
        post = original_post(
            message(
                attachments=[
                    attachment("large.pdf", "application/pdf", size=MAX_UPLOAD + 1)
                ]
            )
        )
        with (
            patch("adapters.outbound.discord.transport.request") as network,
            self.assertRaises(TooLarge),
        ):
            Discord("bot-token").attachments(post)
        network.assert_not_called()

    def test_download_statuses_do_not_follow_redirects_or_disable_source(self):
        for status, expected in (
            (302, WorkUnavailable),
            (403, WorkUnavailable),
            (404, WorkUnavailable),
            (429, Retryable),
            (500, Retryable),
        ):
            with (
                self.subTest(status=status),
                patch(
                    "adapters.outbound.discord.transport.request",
                    return_value=(status, b""),
                ) as network,
            ):
                with self.assertRaises(expected) as caught:
                    Discord("bot-token").attachments(
                        original_post(
                            message(
                                attachments=[attachment("f.pdf", "application/pdf")]
                            )
                        )
                    )
                network.assert_called_once()
                if isinstance(caught.exception, WorkUnavailable):
                    self.assertFalse(caught.exception.deleted)

    def test_total_actual_file_bytes_bound_the_next_download(self):
        post = original_post(
            message(
                attachments=[
                    attachment("a.pdf", "application/pdf", size=1),
                    attachment("b.pdf", "application/pdf", size=6),
                ]
            )
        )
        with (
            patch("adapters.outbound.discord.transport.MAX_UPLOAD", 10),
            patch(
                "adapters.outbound.discord.transport.request",
                return_value=(200, b"12345"),
            ) as network,
        ):
            with self.assertRaises(TooLarge):
                Discord("bot-token").attachments(post)
        network.assert_called_once()


class DiscordFailureTests(DiscordFailureFixture):
    def test_transport_logs_response_codes_and_trace_without_dumping_request(self):
        secret = "sensitive-token-and-content"
        response = {
            "code": 50035,
            "message": secret,
            "errors": {
                "components": {
                    "0": {"_errors": [{"code": "INVALID", "message": secret}]}
                },
                "flags": {},
                secret: {},
            },
        }
        with (
            patch(
                "adapters.outbound.discord.transport.request",
                return_value=(400, json.dumps(response).encode()),
            ),
            self.assertLogs(level="WARNING") as captured,
        ):
            with self.assertRaises(DiscordError):
                Discord(secret).reply(job(token=secret), {"content": secret})
        log = "\n".join(captured.output)
        record = captured.records[0]
        self.assertEqual(
            (record.method, record.http_status, record.discord_code),
            ("PATCH", 400, 50035),
        )
        self.assertIsNotNone(record.exc_info)
        for value in (secret, "/webhooks/", "Authorization", "INVALID"):
            self.assertNotIn(value, log)

    def test_rejection_without_validation_details_is_still_logged(self):
        with (
            patch(
                "adapters.outbound.discord.transport.request",
                return_value=(403, b'{"code":50013}'),
            ),
            self.assertLogs(level="WARNING") as captured,
        ):
            with self.assertRaises(DiscordError):
                Discord("test-token").post(job(), {"content": "work"})
        record = captured.records[0]
        self.assertEqual(
            (record.method, record.http_status, record.discord_code),
            ("POST", 403, 50013),
        )
        self.assertIsNotNone(record.exc_info)


class BotTokenTransportTests(unittest.TestCase):
    def test_invalid_bot_tokens_are_rejected_before_http(self):
        secret = "synthetic-bot-token"
        for token in (
            secret + "\n",
            secret + "\r",
            secret + " ",
            secret + "日本語",
            "",
            None,
            123,
        ):
            with (
                self.subTest(token=repr(token)),
                patch.object(transport, "request") as network,
                self.assertLogs(level="ERROR") as captured,
                self.assertRaisesRegex(ValueError, "invalid_bot_token"),
            ):
                transport.Discord(token).post(job(), {"content": "example"})
            network.assert_not_called()
            self.assertNotIn(secret, "\n".join(captured.output))
