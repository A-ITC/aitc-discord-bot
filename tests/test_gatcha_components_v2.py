"""Single-post Components V2 rendering, file uploads, and delivery recovery."""
from datetime import datetime
from email import policy
from email.parser import BytesParser
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lambda'))
from worker_helpers import process
from adapters.outbound.discord.models import original_post
from domain.errors import Retryable, TooLarge, UnknownDelivery, WorkUnavailable
from adapters.outbound.discord.presenters.gatcha_result import build_gatcha_result_payload
from adapters.outbound.discord.transport import Discord, MAX_UPLOAD
from domain.value_objects.history_status import HistoryStatus as Status
from adapters.shared.discord.component_type import ComponentType as C
import test_gatcha as fixtures
from test_gatcha import add_work, job, APP, AUTHOR, CHANNEL, SOURCE, SENT, NOW, ORIGINAL_URL

CDN = f'https://cdn.discordapp.com/attachments/{CHANNEL}/444444444444444444/'


def attachment(name='image.png', media_type='image/png', *, size=100, **extra):
    return {'filename': name, 'content_type': media_type, 'url': CDN + name, 'size': size, **extra}


def message(*, attachments=(), content='作品本文 @everyone <@555555555555555555>', **extra):
    return {'id': '444444444444444444', 'channel_id': CHANNEL,
            'author': {'id': AUTHOR, 'username': 'alice'},
            'timestamp': '2026-12-08T01:23:45+09:00', 'content': content,
            'attachments': list(attachments), **extra}


def decode_request(headers, body):
    if headers['Content-Type'] == 'application/json':
        return json.loads(body), []
    parsed = BytesParser(policy=policy.default).parsebytes(
        ('MIME-Version: 1.0\r\nContent-Type: ' + headers['Content-Type'] + '\r\n\r\n').encode() + body)
    parts = list(parsed.iter_parts())
    return json.loads(parts[0].get_payload(decode=True)), parts[1:]


class GatchaResultPresenterTests(unittest.TestCase):
    def test_layout_uses_cdn_gallery_then_files_then_original_time(self):
        image, video = attachment(), attachment('SPOILER_clip.mp4', 'video/mp4')
        files = [{'filename': '2-manual.pdf', 'spoiler': False}, {'filename': '3-song.mp3', 'spoiler': True}]
        original = message(attachments=(image, video))
        result = build_gatcha_result_payload(original_post(original), 'https://example.com', 'alice', source_url=ORIGINAL_URL, files=files)
        parts = result['components'][0]['components']
        self.assertEqual([part['type'] for part in parts],
                         [C.SECTION, C.SEPARATOR, C.TEXT_DISPLAY, C.MEDIA_GALLERY,
                          C.FILE, C.FILE, C.TEXT_DISPLAY, C.SEPARATOR, C.SECTION])
        self.assertTrue(parts[0]['components'][0]['content'].endswith(ORIGINAL_URL))
        self.assertTrue(parts[1]['divider'])
        self.assertEqual(parts[2]['content'], original['content'])
        self.assertEqual(parts[3]['items'], [{'media': {'url': image['url']}, 'spoiler': False},
                                            {'media': {'url': video['url']}, 'spoiler': True}])
        self.assertEqual(parts[4]['file']['url'], 'attachment://2-manual.pdf')
        self.assertTrue(parts[5]['spoiler'])
        stamp = int(datetime.fromisoformat(original['timestamp']).timestamp())
        self.assertEqual(parts[6]['content'], f'-# 元の投稿日時：<t:{stamp}:f>')
        self.assertEqual(result['allowed_mentions'], {'parse': []})
        self.assertNotIn('message_reference', result)
        self.assertNotIn('content', result)
        self.assertNotIn('embeds', result)

    def test_text_only_post_has_no_empty_gallery_or_file_components(self):
        parts = build_gatcha_result_payload(original_post(message()), 'https://example.com', None,
                                           source_url=ORIGINAL_URL)['components'][0]['components']
        self.assertEqual([part['type'] for part in parts], [C.SECTION, C.SEPARATOR, C.TEXT_DISPLAY, C.TEXT_DISPLAY])

    def test_attachments_only_post_has_no_empty_body(self):
        parts = build_gatcha_result_payload(original_post(message(content='', attachments=(attachment(),))),
                                           'https://example.com', None, source_url=ORIGINAL_URL)['components'][0]['components']
        self.assertEqual([part['type'] for part in parts], [C.SECTION, C.SEPARATOR, C.MEDIA_GALLERY, C.TEXT_DISPLAY])

    def test_timezone_offsets_describe_the_same_source_instant(self):
        results = [build_gatcha_result_payload(original_post(message(timestamp=stamp)), 'https://example.com', None,
                                              source_url=ORIGINAL_URL)['components'][0]['components'][-1]['content']
                   for stamp in ('2026-12-08T01:23:45+09:00', '2026-12-07T16:23:45Z')]
        self.assertEqual(results[0], results[1])
        with self.assertRaises(ValueError):
            original_post(message(timestamp='2026-12-08T01:23:45'))

    def test_text_budget_includes_attribution_timestamp_and_profile(self):
        result = build_gatcha_result_payload(original_post(message(content='')), 'https://example.com', 'alice', source_url=ORIGINAL_URL)
        parts = result['components'][0]['components']
        overhead = len(parts[0]['components'][0]['content']) + len(parts[-1]['components'][0]['content']) + len(parts[-3]['content'])
        body = 'あ' * (4000 - overhead)
        result = build_gatcha_result_payload(original_post(message(content=body)), 'https://example.com', 'alice', source_url=ORIGINAL_URL)
        self.assertEqual(result['components'][0]['components'][2]['content'], body)
        with self.assertRaises(TooLarge):
            build_gatcha_result_payload(original_post(message(content=body + 'あ')), 'https://example.com', 'alice', source_url=ORIGINAL_URL)

    def test_gallery_limit_and_mime_fallback(self):
        original = original_post(message(attachments=[attachment(f'{i}.png') for i in range(10)]))
        result = build_gatcha_result_payload(original, 'https://example.com', None, source_url=ORIGINAL_URL)
        self.assertEqual(len(result['components'][0]['components'][3]['items']), 10)
        with self.assertRaises(TooLarge):
            original_post(message(attachments=[attachment() for _ in range(11)]))
        for name, expected in (('picture.webp', True), ('movie.mp4', True), ('song.mp3', False), ('manual.pdf', False)):
            with self.subTest(name=name):
                post = original_post(message(attachments=[attachment(name, None)]))
                self.assertIs(post.attachments[0].is_gallery, expected)


class AttachmentTests(unittest.TestCase):
    def test_large_images_and_videos_are_not_downloaded_or_limited_by_upload_size(self):
        post = original_post(message(attachments=[attachment(size=100_000_000),
            attachment('clip.mp4', 'video/mp4', size=200_000_000)]))
        with patch('adapters.outbound.discord.transport.request') as network:
            self.assertEqual(Discord('bot-token').attachments(post, per_file_limit=1), [])
        network.assert_not_called()

    def test_only_other_files_are_downloaded_without_auth_and_with_signed_query(self):
        items = [attachment(), attachment('clip.mp4', 'video/mp4'),
                 attachment('manual.pdf', 'application/pdf', url=CDN + 'manual.pdf?ex=123&hm=private-signature'),
                 attachment('SPOILER_song.mp3', 'audio/mpeg')]
        with patch('adapters.outbound.discord.transport.request', side_effect=[(200, b'pdf-data'), (200, b'audio-data')]) as network:
            files = Discord('bot-token').attachments(original_post(message(attachments=items)))
        self.assertEqual(network.call_count, 2)
        for call in network.call_args_list:
            self.assertEqual(call.args[0], 'cdn.discordapp.com')
            self.assertEqual(call.args[1], 'GET')
            self.assertEqual(call.args[3], {})
        self.assertTrue(network.call_args_list[0].args[2].endswith('?ex=123&hm=private-signature'))
        self.assertEqual([file['filename'] for file in files], ['2-manual.pdf', '3-SPOILER_song.mp3'])
        self.assertEqual([file['data'] for file in files], [b'pdf-data', b'audio-data'])
        self.assertTrue(files[1]['spoiler'])

    def test_untrusted_urls_are_rejected_before_any_network_call(self):
        for url in ('http://cdn.discordapp.com/attachments/a', 'https://evil.example/file.pdf',
                    CDN.replace('cdn.discordapp.com', 'user:password@cdn.discordapp.com') + 'file.pdf',
                    CDN.replace('cdn.discordapp.com', 'cdn.discordapp.com.evil.example') + 'file.pdf',
                    CDN + 'file.pdf#fragment', 'https://cdn.discordapp.com:invalid/file.pdf'):
            with self.subTest(url=url), patch('adapters.outbound.discord.transport.request') as network:
                post = original_post(message(attachments=[attachment('file.pdf', 'application/pdf', url=url)]))
                with self.assertRaises(Retryable):
                    Discord('bot-token').attachments(post)
                network.assert_not_called()

    def test_large_nonmedia_files_are_rejected_before_download(self):
        post = original_post(message(attachments=[attachment('large.pdf', 'application/pdf', size=MAX_UPLOAD + 1)]))
        with patch('adapters.outbound.discord.transport.request') as network, self.assertRaises(TooLarge):
            Discord('bot-token').attachments(post)
        network.assert_not_called()

    def test_download_statuses_do_not_follow_redirects_or_disable_source(self):
        for status, expected in ((302, WorkUnavailable), (403, WorkUnavailable), (404, WorkUnavailable),
                                 (429, Retryable), (500, Retryable)):
            with self.subTest(status=status), patch('adapters.outbound.discord.transport.request', return_value=(status, b'')) as network:
                with self.assertRaises(expected) as caught:
                    Discord('bot-token').attachments(original_post(message(attachments=[attachment('f.pdf', 'application/pdf')])))
                network.assert_called_once()
                if isinstance(caught.exception, WorkUnavailable):
                    self.assertFalse(caught.exception.deleted)

    def test_total_actual_file_bytes_bound_the_next_download(self):
        post = original_post(message(attachments=[attachment('a.pdf', 'application/pdf', size=1),
                                                            attachment('b.pdf', 'application/pdf', size=6)]))
        with patch('adapters.outbound.discord.transport.MAX_UPLOAD', 10), \
             patch('adapters.outbound.discord.transport.request', return_value=(200, b'12345')) as network:
            with self.assertRaises(TooLarge):
                Discord('bot-token').attachments(post)
        network.assert_called_once()


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.DeliveryTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.service, self.discord = self.fixture.service, self.fixture.discord
        self.selected = add_work(self.fixture.store)

    def test_one_multipart_original_reply_contains_entire_result(self):
        original = message(attachments=[attachment(), attachment('clip.mp4', 'video/mp4'),
                            attachment('manual.pdf', 'application/pdf'), attachment('song.mp3', 'audio/mpeg')])
        self.discord.message.side_effect = None
        self.discord.message.return_value = original
        client = Discord('bot-token')
        self.discord.attachments.side_effect = client.attachments
        from adapters.outbound.discord.gateway import DiscordWorkPublisher, DiscordInteractionResponder
        self.service.delivery.publisher = DiscordWorkPublisher(client)
        self.service.notifier.responder = DiscordInteractionResponder(client)
        requests = []
        def network(host, method, path, headers, body=None, **kwargs):
            requests.append((host, method, path, headers, body))
            if host != 'discord.com':
                return 200, b'file-data'
            return 200, json.dumps({'id': SENT}).encode()
        with patch('adapters.outbound.discord.transport.request', side_effect=network):
            process(self.service, job())
            process(self.service, job())
        public = [r for r in requests if r[1] == 'PATCH']
        downloads = [r for r in requests if r[0] != 'discord.com']
        self.assertEqual(len(public), 1)
        self.assertEqual(len(downloads), 2)
        _, _, path, headers, body = public[0]
        self.assertEqual(path, f'/api/v10/webhooks/{APP}/test-token/messages/@original')
        self.assertNotIn('Authorization', headers)
        outgoing, files = decode_request(headers, body)
        self.assertEqual(outgoing['flags'], 32768)
        self.assertEqual(outgoing['allowed_mentions'], {'parse': []})
        self.assertNotIn('nonce', outgoing)
        self.assertNotIn('enforce_nonce', outgoing)
        self.assertNotIn('message_reference', outgoing)
        self.assertIsNone(outgoing['content'])
        self.assertEqual(outgoing['embeds'], [])
        self.assertIsNone(outgoing['poll'])
        self.assertEqual([file.get_filename() for file in files], ['2-manual.pdf', '3-song.mp3'])
        self.assertTrue(all(file.get_payload(decode=True) == b'file-data' for file in files))
        parts = outgoing['components'][0]['components']
        self.assertEqual(parts[2]['content'], original['content'])
        self.assertEqual([item['media']['url'] for item in parts[3]['items']],
                         [item['url'] for item in original['attachments'][:2]])
        self.assertIn('元の投稿日時', parts[6]['content'])
        self.assertFalse(any(r[1] == 'POST' for r in requests))
        saved = self.fixture.store.get_job(job())
        self.assertEqual(saved['status'], 'SUCCESS')
        for obsolete in ('details_payload_json', 'details_message_id', 'token'):
            self.assertNotIn(obsolete, saved)
        self.assertNotIn('file-data', str(saved))
        self.assertNotIn(original['content'], str(saved))

    def test_auto_is_also_one_components_post_without_private_notification(self):
        self.fixture.timer()
        request = job('auto', timer_version='v1')
        process(self.service, request)
        process(self.service, request)
        self.discord.post.assert_called_once()
        self.assertEqual(self.discord.post.call_args.args[1]['flags'], 32768)
        self.assertNotIn('message_reference', self.discord.post.call_args.args[1])
        self.discord.reply.assert_not_called()

    def test_history_completion_retry_does_not_resend_reply_or_download_files(self):
        with patch.object(self.fixture.repositories.gatcha_history, 'complete_delivery', side_effect=Retryable()):
            with self.assertRaises(Retryable):
                process(self.service, job())
        process(self.service, job())
        self.discord.reply.assert_called_once()
        self.discord.post.assert_not_called()
        self.discord.attachments.assert_called_once()
        self.assertEqual(self.fixture.state(), 'SUCCESS')

    def test_unknown_public_send_stops_resends(self):
        self.discord.reply.side_effect = UnknownDelivery()
        with self.assertLogs(level='ERROR'):
            process(self.service, job())
        process(self.service, job())
        self.assertEqual(self.fixture.state(), 'UNKNOWN')
        self.discord.reply.assert_called_once()
        self.discord.post.assert_not_called()

    def test_unavailable_file_skips_candidate_without_disabling_registration(self):
        second = add_work(self.fixture.store, 1)
        self.discord.attachments.side_effect = [WorkUnavailable(), []]
        process(self.service, job())
        self.assertEqual(self.fixture.history()[0]['message_id'], second)
        self.assertTrue(self.fixture.repositories.works.find_by_id(SOURCE, CHANNEL, self.selected).active)
        self.discord.reply.assert_called_once()

    def test_attachment_budget_failure_retries_before_public_send(self):
        self.discord.attachments.side_effect = Retryable('preparation_budget')
        with self.assertRaises(Retryable):
            process(self.service, job())
        self.assertEqual(self.fixture.state(), 'RETRY')
        self.discord.post.assert_not_called()
        self.discord.reply.assert_not_called()

    def test_copyable_text_on_messages_not_supported_by_native_forward_is_included(self):
        self.discord.message.side_effect = None
        self.discord.message.return_value = message(type=6, poll={})
        process(self.service, job())
        self.assertEqual(self.fixture.state(), 'SUCCESS')
        self.assertEqual(self.discord.reply.call_args.args[1]['components'][0]['components'][2]['content'], message()['content'])

    def test_old_delivered_job_never_creates_a_second_public_post(self):
        self.fixture.store.update_job(job(), status=Status.DELIVERED, posted_message_id=SENT)
        process(self.service, job())
        self.assertEqual(self.fixture.state(), 'SUCCESS')
        self.discord.post.assert_not_called()
        self.discord.reply.assert_not_called()

    def test_old_details_sending_job_becomes_unknown_after_lease_without_posting(self):
        self.fixture.store.update_job(job(), status=Status.DETAILS_SENDING, leaseUntil=NOW - 1, posted_message_id=SENT)
        process(self.service, job())
        self.assertEqual(self.fixture.state(), 'UNKNOWN')
        self.discord.post.assert_not_called()
