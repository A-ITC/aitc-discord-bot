"""Command receipt, asynchronous execution and posting history integration."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lambda'))
from worker_helpers import process
from adapters.inbound.discord.history import history_job
from adapters.inbound.sqs.messages import execution_job
from adapters.config import Config
from adapters.inbound.discord.interactions import dispatch as _dispatch
from composition import interaction_dependencies

def dispatch(request, config):
    return _dispatch(request, config, interaction_dependencies())

from adapters.inbound.http.responses import RequestError
from adapters import aws_runtime as runtime
from domain.errors import Retryable
from domain.services.gatcha_rules import ADMIN_ROLE_ID
from adapters.outbound.dynamodb import GatchaRepositories
from composition import build_service as Service
from domain.value_objects.history_status import HistoryStatus
from domain.value_objects.command_action import CommandAction
from fake_dynamodb import MemoryTable

APP, GUILD, CHANNEL = '111111111111111111', '222222222222222222', '333333333333333333'
NOW = 1000000


def interaction(name='ping', options=None):
    return {'id': '777777777777777777', 'application_id': APP, 'type': 2,
            'guild_id': GUILD, 'channel_id': CHANNEL, 'token': 'private-token',
            'member': {'roles': [ADMIN_ROLE_ID]},
            'data': {'type': 1, 'name': name, 'options': options or []}}


class CommandHistoryTests(unittest.TestCase):
    """コマンド受付と非同期処理をまたぐ履歴の整合性を検証する。
    受付の重複、管理操作、手動抽選と自動投稿の履歴分離を確認する。
    メモリー上のRepositoryと依存の差し替えで、外部通信を行わず実行する。"""
    def setUp(self):
        self.table, self.queue = MemoryTable(), Mock()
        self.repositories = GatchaRepositories(table=self.table)
        self.config = Config(APP, b'0' * 32, frozenset({GUILD}))
        patches = [patch.object(runtime, 'aws', return_value=(self.repositories, self.queue, None)),
                   patch.object(runtime, 'settings', return_value=(GUILD, 'https://example.com')),
                   patch.object(runtime.time, 'time', return_value=NOW),
                   patch.dict('os.environ', GATCHA_QUEUE_URL='queue')]
        for context in patches:
            context.start()
            self.addCleanup(context.stop)
        callback = patch('adapters.outbound.discord.transport.Discord.acknowledge', return_value=True)
        error_reply = patch('adapters.outbound.discord.transport.Discord.reply')
        self.callback, self.error_reply = callback.start(), error_reply.start()
        self.addCleanup(callback.stop)
        self.addCleanup(error_reply.stop)
        self.discord = Mock()
        self.discord.channel.return_value = {'id': CHANNEL, 'guild_id': GUILD, 'type': 0}
        self.discord.message.return_value = {'id': '444444444444444444', 'channel_id': CHANNEL,
                                             'timestamp': '2026-01-01T00:00:00Z',
                                             'content': 'work', 'attachments': [],
                                             'author': {'id': '555555555555555555', 'username': 'author'}}
        self.discord.attachments.return_value = []
        self.discord.guild_member.return_value = None
        self.discord.reply.return_value = self.discord.post.return_value = {'id': '666666666666666666'}
        self.service = Service(self.repositories, self.discord, Mock(resolve=Mock(return_value=None)),
                               GUILD, {GUILD}, 'https://example.com', clock=lambda: NOW)

    def record(self, request):
        return self.repositories.slash_commands_history.find_by_job(history_job(request))

    def queued_job(self):
        return json.loads(self.queue.send_message.call_args.kwargs['MessageBody'])

    def draw(self):
        request = interaction('gatcha', [{'type': 1, 'name': 'draw'}])
        self.table.put(f'SOURCES|{GUILD}', CHANNEL, channel_id=CHANNEL, active=True)
        self.table.put(f'WORKS|{GUILD}', f'{CHANNEL}|444444444444444444', channel_id=CHANNEL,
                       message_id='444444444444444444', active=True)
        self.assertIsNone(dispatch(request, self.config))
        return request, self.queued_job()

    def test_ping_has_one_command_history_with_empty_subcommand_and_no_tokens(self):
        request = interaction()
        for _ in range(2):
            self.assertIsNone(dispatch(request, self.config))
            self.assertEqual(self.callback.call_args.args[1], {'type': 5, 'data': {'flags': 64}})
            process(self.service, self.queued_job())
        self.assertEqual(self.discord.reply.call_args.args[1]['content'], 'Pong!')
        self.discord.reply.assert_called_once()
        self.assertEqual(len(self.table.items), 1)
        record = self.record(request)
        self.assertEqual(record.action, CommandAction(command='ping', sub_command=''))
        self.assertIs(record.status, HistoryStatus.SUCCESS)
        self.assertIsNone(record.source_guild_id)
        self.assertNotIn('private-token', str(self.table.items))
        self.assertEqual(self.queue.send_message.call_count, 2)

    def test_discord_protocol_ping_and_forbidden_guild_do_not_create_command_history(self):
        self.assertEqual(dispatch({'type': 1}, self.config), {'type': 1})
        request = interaction()
        request['guild_id'] = '999999999999999999'
        with self.assertRaises(RequestError):
            dispatch(request, self.config)
        self.assertEqual(self.table.items, {})

    def test_unknown_command_records_only_command_path_without_arbitrary_options(self):
        request = interaction('future', [{'type': 2, 'name': 'group', 'options': [
            {'type': 1, 'name': 'run', 'options': [{'type': 3, 'name': 'secret', 'value': 'private-option'}]}]}])
        dispatch(request, self.config)
        process(self.service, self.queued_job())
        record = self.record(request)
        self.assertEqual(record.action, CommandAction(command='future', sub_command='group run'))
        self.assertIs(record.status, HistoryStatus.FAILED)
        self.assertEqual(record.result, 'unsupported_command')
        self.assertNotIn('private-option', str(self.table.items))

    def test_invalid_ping_options_are_recorded_as_failed(self):
        request = interaction(options=[{'type': 3, 'name': 'extra', 'value': 'private-option'}])
        dispatch(request, self.config)
        process(self.service, self.queued_job())
        self.assertEqual(self.record(request).result, 'invalid_command')
        self.assertIs(self.record(request).status, HistoryStatus.FAILED)

    def test_rejected_management_command_is_queued_and_fails_in_worker(self):
        request = interaction('gatcha', [{'type': 2, 'name': 'channel', 'options': [{'type': 1, 'name': 'add'}]}])
        request['member']['roles'] = []
        self.assertIsNone(dispatch(request, self.config))
        self.assertEqual(self.callback.call_args.args[1]['type'], 5)
        self.assertIs(self.record(request).status, HistoryStatus.QUEUED)
        process(self.service, self.queued_job())
        record = self.record(request)
        self.assertEqual(record.action, CommandAction(command='gatcha', sub_command='channel add'))
        self.assertIs(record.status, HistoryStatus.FAILED)
        self.queue.send_message.assert_called_once()
        self.discord.channel.assert_not_called()

    def test_management_receipt_can_be_claimed_immediately_and_repeated_intake_preserves_success(self):
        request = interaction('gatcha', [{'type': 2, 'name': 'channel', 'options': [{'type': 1, 'name': 'add'}]}])
        dispatch(request, self.config)
        self.assertIs(self.record(request).status, HistoryStatus.QUEUED)
        job = self.queued_job()
        process(self.service, job)
        self.assertIs(self.record(request).status, HistoryStatus.SUCCESS)
        dispatch(request, self.config)
        self.assertIs(self.record(request).status, HistoryStatus.SUCCESS)
        process(self.service, self.queued_job())
        self.discord.reply.assert_called_once()
        self.assertEqual(len(self.table.items), 2)  # source channel plus command history

    def test_context_menu_registration_is_recorded_as_a_gatcha_command(self):
        request = interaction()
        request['data'] = {'type': 3, 'name': 'gatcha register', 'target_id': '444444444444444444'}
        self.table.put(f'SOURCES|{GUILD}', CHANNEL, channel_id=CHANNEL, active=True)
        dispatch(request, self.config)
        process(self.service, self.queued_job())
        record = self.record(request)
        self.assertEqual(record.action, CommandAction(command='gatcha', sub_command='register'))
        self.assertEqual(record.target_message_id, '444444444444444444')
        self.assertIs(record.status, HistoryStatus.SUCCESS)
        self.assertFalse(any(pk.startswith('GATCHA_HISTORY|') for pk, _ in self.table.items))

    def test_manual_draw_keeps_separate_command_and_posting_records(self):
        request, job = self.draw()
        self.assertIs(self.record(request).status, HistoryStatus.QUEUED)
        self.assertIsNone(self.repositories.gatcha_history.find_by_job({**execution_job(job), 'source_guild_id': GUILD}))
        process(self.service, job)
        posted = self.repositories.gatcha_history.find_by_job({**execution_job(job), 'source_guild_id': GUILD})
        command = self.record(request)
        self.assertIs(command.status, HistoryStatus.SUCCESS)
        self.assertIs(posted.status, HistoryStatus.SUCCESS)
        self.assertEqual(posted.posted_message_id, '666666666666666666')
        self.assertFalse(hasattr(posted, 'action'))
        self.assertFalse(hasattr(posted, 'skipped'))
        self.assertFalse(hasattr(command, 'posted_message_id'))
        self.assertEqual(command.action, CommandAction(command='gatcha', sub_command='draw'))
        self.assertEqual(len(self.repositories.gatcha_history.list_recent_successes(GUILD, GUILD, 'MANUAL')), 1)

    def test_command_history_failure_after_post_is_recovered_without_posting_again(self):
        request, job = self.draw()
        with patch.object(self.repositories.slash_commands_history, 'update_pending', side_effect=Retryable()):
            with self.assertRaises(Retryable):
                process(self.service, job)
        self.assertIs(self.record(request).status, HistoryStatus.QUEUED)
        process(self.service, job)
        self.assertIs(self.record(request).status, HistoryStatus.SUCCESS)
        self.discord.reply.assert_called_once()

    def test_uncertain_enqueue_keeps_the_job_executable_and_later_success_replaces_the_error(self):
        request, job = self.draw()
        self.queue.send_message.side_effect = RuntimeError('private-transport-error')
        self.assertIsNone(dispatch(request, self.config))
        self.assertIn('処理が続く可能性', self.error_reply.call_args.args[1]['content'])
        self.assertIs(self.record(request).status, HistoryStatus.RETRY)
        process(self.service, job)
        self.assertIs(self.record(request).status, HistoryStatus.SUCCESS)
        self.assertEqual(self.record(request).result, 'completed')
        self.assertNotIn('private-transport-error', str(self.table.items))

    def test_automatic_post_has_no_slash_command_history(self):
        _, job = self.draw()
        self.table.items = {key: item for key, item in self.table.items.items()
                            if not key[0].startswith('SLASH_COMMANDS_HISTORY|')}
        automatic = {**execution_job(job), 'id': 'auto-job', 'action': {'command': 'gatcha', 'sub_command': 'auto'},
                     'source_guild_id': GUILD,
                     'timer_version': 'v1'}
        for name in ('data', 'roles', 'args'):
            automatic.pop(name, None)
        automatic.update(version=1, kind='scheduled', deadline=automatic['created_at'] + 300)
        automatic.pop('token')
        automatic.pop('application_id')
        self.repositories.timers.save(GUILD, channel_id=CHANNEL, source_guild_id=GUILD,
                                      slots=[{'day': 0, 'hour': 9}], revision='v1')
        self.discord.post.return_value = {'id': '666666666666666666'}
        process(self.service, automatic)
        self.assertIs(self.repositories.gatcha_history.find_by_job(automatic).status, HistoryStatus.SUCCESS)
        self.assertFalse(any(pk.startswith('SLASH_COMMANDS_HISTORY|') for pk, _ in self.table.items))



if __name__ == '__main__':
    unittest.main()
