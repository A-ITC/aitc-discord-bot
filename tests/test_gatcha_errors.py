"""Discord rejection diagnostics and user guidance without exposing request data."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lambda'))
from worker_helpers import process

from adapters.outbound.discord.errors import DiscordError
from domain.errors import Retryable
from adapters.outbound.discord.transport import Discord
import test_gatcha as fixtures
from test_gatcha import add_work, job


class DiscordFailureTests(unittest.TestCase):
    def fixture(self):
        fixture = fixtures.DeliveryTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        add_work(fixture.store)
        return fixture

    def test_rejection_logs_job_and_codes_and_displays_specific_guidance(self):
        cases = ((400, 50035, '送信形式', 'invalid_request'), (401, 0, 'Bot Token', 'authentication_failed'),
                 (403, 50013, '権限', 'access_denied'), (404, 10003, '見つかりません', 'not_found'),
                 (405, 0, 'Discord API', 'rejected'))
        for status, code, guidance, reason in cases:
            with self.subTest(status=status):
                fixture = self.fixture()
                fixture.discord.post.side_effect = DiscordError(status, code)
                with self.assertLogs(level='ERROR') as captured:
                    process(fixture.service, job())
                log = '\n'.join(captured.output)
                record = next(json.loads(r.getMessage()) for r in captured.records
                              if json.loads(r.getMessage()).get('event') == 'business_result')
                self.assertEqual(record['exception_type'], 'ExternalOperationRejected')
                self.assertEqual(record['reason_code'], reason)
                self.assertEqual(record['business_status'], 'FAILED')
                self.assertNotIn('test-token', log)
                self.assertIn(guidance, fixture.discord.reply.call_args.args[1]['content'])
                self.assertEqual(fixture.state(), 'FAILED')
                self.assertEqual(fixture.history(), [])
                process(fixture.service, job())
                fixture.discord.post.assert_called_once()
                fixture.discord.reply.assert_called_once()

    def test_bad_request_notification_retry_does_not_repeat_public_send(self):
        fixture = self.fixture()
        fixture.discord.post.side_effect = DiscordError(400, 50035)
        fixture.discord.reply.side_effect = Retryable()
        with self.assertLogs(level='ERROR'), self.assertRaises(Retryable):
            process(fixture.service, job())
        self.assertEqual(fixture.state(), 'NOTIFYING')
        notification = fixture.discord.reply.call_args.args[1]
        fixture.discord.reply.side_effect = None
        process(fixture.service, job())
        fixture.discord.post.assert_called_once()
        self.assertEqual(fixture.discord.reply.call_count, 2)
        self.assertEqual(fixture.discord.reply.call_args.args[1], notification)
        self.assertEqual(fixture.state(), 'FAILED')

    def test_transport_logs_only_known_field_names_and_error_codes(self):
        secret = 'sensitive-token-and-content'
        response = {'code': 50035, 'message': secret, 'errors': {
            'components': {'0': {'_errors': [{'code': 'INVALID', 'message': secret}]}},
            'flags': {}, secret: {}}}
        with patch('adapters.outbound.discord.transport.request', return_value=(400, json.dumps(response).encode())), \
                self.assertLogs(level='WARNING') as captured:
            with self.assertRaises(DiscordError):
                Discord(secret).reply(job(token=secret), {'content': secret})
        log = '\n'.join(captured.output)
        record = json.loads(captured.records[0].getMessage())
        self.assertEqual((record['method'], record['http_status'], record['discord_code']), ('PATCH', 400, 50035))
        self.assertEqual(record['invalid_fields'], ['components', 'flags'])
        for value in (secret, '/webhooks/', 'Authorization', 'INVALID'):
            self.assertNotIn(value, log)

    def test_rejection_without_validation_details_is_still_logged(self):
        with patch('adapters.outbound.discord.transport.request', return_value=(403, b'{"code":50013}')), \
                self.assertLogs(level='WARNING') as captured:
            with self.assertRaises(DiscordError):
                Discord('test-token').post(job(), {'content': 'work'})
        record = json.loads(captured.records[0].getMessage())
        self.assertEqual((record['method'], record['http_status'], record['discord_code']), ('POST', 403, 50013))
        self.assertEqual(record['invalid_fields'], [])
