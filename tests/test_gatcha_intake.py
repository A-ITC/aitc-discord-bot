"""Signed callback-first intake, persistence and failure recovery without real HTTP/AWS."""
import json
import os
from pathlib import Path
import subprocess
import sys
import textwrap
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'lambda'))
from worker_helpers import process
from adapters import aws_runtime as runtime
from domain.services.gatcha_rules import ADMIN_ROLE_ID
from adapters.outbound.dynamodb import GatchaRepositories
from composition import build_service as Service
from adapters.outbound.discord.transport import DiscordError
from domain.value_objects.history_status import HistoryStatus
from adapters.inbound.discord.history import history_job
from fake_dynamodb import MemoryTable
from test_interactions import interactions, event_for, APP_ID, GUILD_ID

CHANNEL = '333333333333333333'
NOW = 1000000


class CallbackIntakeTests(unittest.TestCase):
    """署名付きコマンドの初回応答とジョブ投入の順序を検証する。
    AWS初期化前の応答、権限拒否、投入結果不明と重複受信を確認する。
    HTTPとAWSをモックし、Tokenのログ漏出も検出する。"""
    def setUp(self):
        self.table, self.queue = MemoryTable(), Mock()
        self.repositories = GatchaRepositories(table=self.table)
        self.events = []
        self.request = {'type': 2, 'id': '777777777777777777', 'application_id': APP_ID,
                        'guild_id': GUILD_ID, 'channel_id': CHANNEL, 'token': 'private-interaction-token',
                        'member': {'roles': [ADMIN_ROLE_ID]}, 'data': {'type': 1, 'name': 'gatcha',
                        'options': [{'type': 2, 'name': 'channel', 'options': [{'type': 1, 'name': 'add'}]}]}}
        self.network = self.enter(patch('adapters.outbound.discord.transport.request', side_effect=self.http))
        self.aws = self.enter(patch.object(runtime, 'aws', side_effect=self.aws_clients))
        self.enter(patch.object(runtime, 'settings', return_value=(GUILD_ID, 'https://example.com')))
        self.enter(patch.object(runtime.time, 'time', return_value=NOW))
        self.enter(patch.dict(os.environ, GATCHA_QUEUE_URL='queue'))
        self.queue.send_message.side_effect = lambda **kwargs: self.events.append('queue')

    def enter(self, context):
        value = context.start()
        self.addCleanup(context.stop)
        return value

    def http(self, host, method, path, headers, body, **kwargs):
        self.assertNotIn('Authorization', headers)
        if method == 'POST' and path.endswith('/callback'):
            self.events.append('callback')
            self.assertEqual(kwargs['timeout'], 2)
            return 204, b''
        if method == 'PATCH' and path.endswith('/messages/@original'):
            self.events.append('error_reply')
            return 200, b'{"id":"888888888888888888"}'
        raise AssertionError('Unexpected HTTP request')

    def aws_clients(self):
        self.assertIn('callback', self.events, 'AWS must not initialize before the callback completes')
        self.events.append('aws')
        return self.repositories, self.queue, None

    def invoke(self, request=None):
        response = interactions.lambda_handler(event_for(request or self.request), Mock(aws_request_id='request'))
        return response

    def record(self):
        return self.repositories.slash_commands_history.find_by_job(history_job(self.request))

    def worker(self):
        discord = Mock()
        discord.channel.return_value = {'id': CHANNEL, 'guild_id': GUILD_ID, 'type': 0}
        service = Service(self.repositories, discord, Mock(), GUILD_ID, {GUILD_ID}, 'https://example.com', clock=lambda: NOW)
        return service, discord

    def test_signed_management_call_acknowledges_before_aws_and_finishes_by_editing_original(self):
        response = self.invoke()
        self.assertEqual(response, {'statusCode': 202, 'body': '', 'isBase64Encoded': False})
        self.assertEqual(self.events, ['callback', 'aws', 'queue'])
        payload = json.loads(self.network.call_args.args[4])
        self.assertEqual(payload, {'type': 5, 'data': {'flags': 64}})
        self.assertIs(self.record().status, HistoryStatus.QUEUED)
        job = json.loads(self.queue.send_message.call_args.kwargs['MessageBody'])
        service, discord = self.worker()
        process(service, job)
        self.assertTrue(self.repositories.sources.find_by_id(GUILD_ID, CHANNEL).active)
        self.assertIs(self.record().status, HistoryStatus.SUCCESS)
        discord.reply.assert_called_once()
        self.assertIn('登録元に追加', discord.reply.call_args.args[1]['content'])

    def test_invalid_signature_and_context_make_no_callback_or_aws_calls(self):
        event = event_for(self.request)
        event['body'] += ' '
        self.assertEqual(interactions.lambda_handler(event, None)['statusCode'], 401)
        self.assertEqual(self.invoke({**self.request, 'guild_id': '999999999999999999'})['statusCode'], 403)
        self.network.assert_not_called()
        self.aws.assert_not_called()

    def test_invalid_management_role_is_deferred_and_rejected_in_worker(self):
        response = self.invoke({**self.request, 'member': {'roles': []}})
        self.assertEqual(response['statusCode'], 202)
        payload = json.loads(self.network.call_args.args[4])
        self.assertEqual(payload, {'type': 5, 'data': {'flags': 64}})
        self.assertEqual(self.events, ['callback', 'aws', 'queue'])
        service, discord = self.worker()
        process(service, json.loads(self.queue.send_message.call_args.kwargs['MessageBody']))
        self.assertIn('指定管理者ロール', discord.reply.call_args.args[1]['content'])
        discord.channel.assert_not_called()
        self.assertIsNone(self.repositories.sources.find_by_id(GUILD_ID, CHANNEL))
        self.assertEqual(self.record().result, 'invalid_command')
        self.queue.send_message.assert_called_once()

    def test_discord_option_types_are_checked_before_callback_storage_and_queue(self):
        cases = [(3, 9), (4, '9'), (4, True), (5, 0), (6, 123), (7, 123),
                 (8, False), (9, 123), (10, True), (11, 123)]
        for option_type, value in cases:
            incoming = {**self.request, 'data': {'type': 1, 'name': 'future',
                        'options': [{'type': option_type, 'name': 'argument', 'value': value}]}}
            with self.subTest(option_type=option_type, value=value):
                self.assertEqual(self.invoke(incoming)['statusCode'], 400)
        self.network.assert_not_called()
        self.aws.assert_not_called()
        self.queue.send_message.assert_not_called()
        self.assertEqual(self.table.items, {})

    def test_ambiguous_hierarchy_and_duplicate_arguments_are_rejected_before_callback(self):
        cases = [
            [{'type': 1, 'name': 'draw'}, {'type': 1, 'name': 'remove'}],
            [{'type': 2, 'name': 'timer'}],
            [{'type': 2, 'name': 'timer', 'value': 'bad', 'options': [{'type': 1, 'name': 'remove'}]}],
            [{'type': 1, 'name': 'draw', 'options': [{'type': 1, 'name': 'extra'}]}],
            [{'type': 3, 'name': 'guild', 'value': GUILD_ID}, {'type': 3, 'name': 'guild', 'value': GUILD_ID}],
        ]
        for options in cases:
            with self.subTest(options=options):
                self.assertEqual(self.invoke({**self.request, 'data': {'type': 1, 'name': 'gatcha', 'options': options}})['statusCode'], 400)
        self.network.assert_not_called()
        self.aws.assert_not_called()
        self.queue.send_message.assert_not_called()
        self.assertEqual(self.table.items, {})

    def test_invalid_callback_token_is_rejected_before_any_external_io(self):
        self.aws.side_effect = None
        self.aws.return_value = (self.repositories, self.queue, None)
        response = self.invoke({**self.request, 'token': 'bad/token'})
        self.assertEqual(response['statusCode'], 400)
        self.assertIsNone(self.record())
        self.aws.assert_not_called()
        self.network.assert_not_called()
        self.queue.send_message.assert_not_called()

    def test_callback_failure_does_not_persist_or_execute_a_command(self):
        self.network.return_value = (404, b'{"code":10062}')
        self.network.side_effect = None
        with self.assertLogs(level='INFO') as logs:
            response = self.invoke()
        self.assertEqual(response['statusCode'], 500)
        self.aws.assert_not_called()
        self.queue.send_message.assert_not_called()
        self.assertEqual(self.table.items, {})
        records = [json.loads(r.getMessage()) for r in logs.records]
        self.assertTrue(any(r.get('http_status') == 404 and r.get('discord_code') == 10062 for r in records))
        self.assertNotIn(self.request['token'], '\n'.join(logs.output))

    def test_aws_initialization_failure_edits_placeholder_and_returns_empty_202(self):
        self.aws.side_effect = RuntimeError('private-initialization-details')
        with self.assertLogs(level='INFO') as logs:
            response = self.invoke()
        self.assertEqual(response['statusCode'], 202)
        self.assertEqual(response['body'], '')
        self.assertEqual(self.events, ['callback', 'error_reply'])
        self.assertIn('受付処理に失敗', json.loads(self.network.call_args.args[4])['content'])
        self.assertNotIn('private-initialization-details', '\n'.join(logs.output))
        self.queue.send_message.assert_not_called()

    def test_history_failure_does_not_enqueue_and_marks_known_failure(self):
        self.enter(patch.object(self.repositories.slash_commands_history, 'receive', side_effect=RuntimeError('storage')))
        with self.assertLogs(level='INFO') as captured:
            response = self.invoke()
        self.assertEqual(response['statusCode'], 202)
        self.assertIs(self.record().status, HistoryStatus.FAILED)
        self.queue.send_message.assert_not_called()
        self.assertEqual(self.events, ['callback', 'aws', 'error_reply'])
        records = [json.loads(r.getMessage()) for r in captured.records]
        summary = next(r for r in records if r['event'] == 'http_completed')
        self.assertEqual((summary['processing_status'], summary['intake_status']), ('acknowledged', 'receipt_failed'))
        self.assertTrue(any(r['stage'] == 'acknowledged' for r in records))
        self.assertFalse(any(r['stage'] == 'queued' for r in records))

    def test_uncertain_queue_send_preserves_retry_and_warns_that_processing_may_continue(self):
        self.queue.send_message.side_effect = RuntimeError('private-queue-details')
        with self.assertLogs(level='INFO') as captured:
            response = self.invoke()
        self.assertEqual(response['statusCode'], 202)
        self.assertIs(self.record().status, HistoryStatus.RETRY)
        self.assertEqual(self.record().result, 'intake_failure')
        self.assertIn('処理が続く可能性', json.loads(self.network.call_args.args[4])['content'])
        records = [json.loads(r.getMessage()) for r in captured.records]
        summary = next(r for r in records if r['event'] == 'http_completed')
        self.assertEqual((summary['http_status'], summary['intake_status']), (202, 'enqueue_unknown'))
        self.assertTrue(any(r['stage'] == 'receipt_saved' for r in records))
        self.assertFalse(any(r['stage'] == 'queued' for r in records))

    def test_worker_success_during_uncertain_send_is_not_overwritten_with_intake_error(self):
        service, discord = self.worker()
        def send(**kwargs):
            process(service, json.loads(kwargs['MessageBody']))
            raise RuntimeError('Response lost after enqueue')
        self.queue.send_message.side_effect = send
        with self.assertLogs(level='INFO'):
            self.assertEqual(self.invoke()['statusCode'], 202)
        self.assertIs(self.record().status, HistoryStatus.SUCCESS)
        self.assertEqual(self.events, ['callback', 'aws'])
        discord.reply.assert_called_once()

    def test_duplicate_acknowledgement_preserves_completed_command_and_does_not_repeat_management(self):
        self.invoke()
        service, discord = self.worker()
        process(service, json.loads(self.queue.send_message.call_args.kwargs['MessageBody']))
        self.network.side_effect = None
        self.network.return_value = (400, b'{"code":40060}')
        self.assertEqual(self.invoke()['statusCode'], 202)
        process(service, json.loads(self.queue.send_message.call_args.kwargs['MessageBody']))
        self.assertIs(self.record().status, HistoryStatus.SUCCESS)
        discord.reply.assert_called_once()

    def test_error_reply_failure_does_not_send_a_second_initial_response_or_leak_tokens(self):
        self.aws.side_effect = RuntimeError('private-initialization-details')
        self.network.side_effect = [(204, b''), (404, b'{"code":10015}')]
        with self.assertLogs(level='INFO') as logs:
            self.assertEqual(self.invoke()['statusCode'], 202)
        self.assertEqual(self.network.call_count, 2)
        self.assertTrue(any(json.loads(r.getMessage()).get('stage') == 'error_reply' for r in logs.records))
        self.assertNotIn(self.request['token'], '\n'.join(logs.output))

    def test_callback_path_imports_no_aws_sdk_in_a_fresh_process(self):
        code = textwrap.dedent('''
            import json, sys
            from unittest.mock import patch
            from adapters.config import Config
            from composition import interaction_dependencies
            from adapters.inbound.discord.interactions import dispatch
            from adapters import aws_runtime as runtime
            class CallbackReached(Exception):
                """初回応答の通信処理へ到達したことを知らせるテスト用例外。
                別プロセスの受付テストで、Callbackに到達した時点で処理を止める。
                その時点でAWS SDKの初期化や通信が起きていないことを確認する。"""
                pass
            def callback(*args, **kwargs):
                assert 'boto3' not in sys.modules
                assert 'botocore' not in sys.modules
                assert args[1] == 'POST' and args[2].endswith('/callback')
                raise CallbackReached()
            request = json.loads(sys.argv[1])
            config = Config(request['application_id'], b'0' * 32, frozenset([request['guild_id']]))
            with patch.object(runtime, 'settings', return_value=(request['guild_id'], 'https://example.com')), \\
                 patch.object(runtime, 'aws', side_effect=AssertionError('AWS before callback')) as aws, \\
                 patch('adapters.outbound.discord.transport.request', side_effect=callback):
                try: dispatch(request, config, interaction_dependencies())
                except CallbackReached: pass
                else: raise AssertionError('No callback')
                aws.assert_not_called()
        ''')
        result = subprocess.run([sys.executable, '-c', code, json.dumps(self.request)], capture_output=True, text=True,
                                env=dict(os.environ, PYTHONPATH=str(ROOT / 'lambda')))
        self.assertEqual(result.returncode, 0, result.stderr)



if __name__ == '__main__':
    unittest.main()
