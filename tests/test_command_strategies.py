"""End-to-end command envelopes, hierarchical dispatch and execution recovery."""
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lambda'))
import command_worker_handler as worker
from discord_bot.bootstrap import command_dispatcher, interaction_dependencies, worker_service
from discord_bot.commands.history import history_job
from discord_bot.commands.messages import prepare, decode_message
from discord_bot.config import Config
from discord_bot.gatcha import runtime
from discord_bot.gatcha.domain import ADMIN_ROLE_ID
from discord_bot.gatcha.errors import Retryable, UnknownDelivery
from discord_bot.gatcha.valueobjects.history_status import HistoryStatus as Status
from discord_bot.interactions import dispatch, parse_interaction
import test_gatcha as fixtures
from test_gatcha import interaction, SOURCE, DEST, APP, NOW, add_work, job


class CommandStrategyTests(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.DeliveryTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture
        self.service, self.repositories, self.discord = fixture.service, fixture.repositories, fixture.discord
        self.config = Config(APP, b'0' * 32, frozenset({SOURCE, DEST}))

    def message(self, request):
        return json.loads(json.dumps(prepare(parse_interaction(json.dumps(request).encode()), self.config, now=NOW)))

    def history(self, request):
        return self.repositories.slash_commands_history.find_by_job(history_job(request))

    def test_one_queue_message_preserves_each_command_shape_through_execution(self):
        requests = [interaction(name='ping'), interaction(options=[{'type': 1, 'name': 'draw'}]),
            interaction(options=[{'type': 2, 'name': 'channel', 'options': [{'type': 1, 'name': 'add'}]}], roles=[ADMIN_ROLE_ID]),
            fixtures.CommandTests().timer_request(),
            {**interaction(roles=[ADMIN_ROLE_ID]), 'data': {'type': 3, 'name': 'gatcha register', 'target_id': '444444444444444440'}}]
        add_work(self.fixture.store)
        requests[3]['data']['options'][0]['options'][0]['options'][0]['value'] = SOURCE
        for index, request in enumerate(requests):
            request['id'] = str(int(request['id']) + index)
            queue = Mock()
            with patch.object(runtime, 'aws', return_value=(self.repositories, queue, None)), \
                 patch('discord_bot.gatcha.transport.Discord.acknowledge', return_value=True) as ack, \
                 patch.dict(os.environ, GATCHA_QUEUE_URL='queue'), \
                 patch('discord_bot.commands.messages.time.time', return_value=NOW):
                self.assertIsNone(dispatch(request, self.config, interaction_dependencies()))
            queue.send_message.assert_called_once()
            self.assertEqual(ack.call_args.args[1], {'type': 5, 'data': {'flags': 64}})
            message = json.loads(queue.send_message.call_args.kwargs['MessageBody'])
            self.assertEqual(message['data'], request['data'])
            self.assertEqual(message['version'], 1)
            self.assertEqual(message['kind'], 'command')
            self.assertNotIn('source_guild_id', message)
            self.assertNotIn('slots', str(message))
            self.service.process(message)
            self.assertIs(self.history(request).status, Status.SUCCESS)
            queue.send_message.assert_called_once()  # No additional send during delegation.
        self.assertEqual(self.discord.post.call_count, 1)

    def test_strategy_selection_is_pure_and_names_follow_the_command_hierarchy(self):
        no_io = Mock(side_effect=AssertionError('I/O during selection'))
        tree = command_dispatcher(no_io, no_io, no_io, no_io, {SOURCE, DEST})
        self.assertEqual(type(tree.strategies['ping']).__name__, 'PingStrategy')
        gatcha = tree.strategies['gatcha']
        for name, (_, strategy) in gatcha.children.items():
            self.assertTrue(type(strategy).__name__.startswith('Gatcha'))
            if name in ('channel', 'timer'):
                self.assertEqual(type(strategy).__name__, f'Gatcha{name.title()}GroupStrategy')
                for child, leaf in strategy.children.items():
                    self.assertEqual(type(leaf).__name__, f'Gatcha{name.title()}{child.title()}Strategy')
        no_io.assert_not_called()

    def test_malformed_hierarchy_and_permission_fail_only_in_command_history(self):
        data = [
            {'type': 1, 'name': 'gatcha'},
            {'type': 1, 'name': 'gatcha', 'options': [{'type': 1, 'name': 'auto'}]},
            {'type': 1, 'name': 'gatcha', 'options': [{'type': 1, 'name': 'channel', 'options': [{'type': 1, 'name': 'add'}]}]},
            {'type': 1, 'name': 'gatcha', 'options': [{'type': 2, 'name': 'channel', 'options': [{'type': 2, 'name': 'add'}]}]},
            {'type': 1, 'name': 'gatcha', 'options': [{'type': 2, 'name': 'channel'}]},
            {'type': 1, 'name': 'gatcha', 'options': [{'type': 2, 'name': 'channel', 'options': [{'type': 1, 'name': 'unknown'}]}]},
            {'type': 1, 'name': 'gatcha', 'options': [{'type': 1, 'name': 'draw', 'options': [{'type': 1, 'name': 'extra'}]}]},
            {'type': 1, 'name': 'gatcha', 'options': [{'type': 1, 'name': 'draw'}, {'type': 1, 'name': 'draw'}]},
            {'type': 1, 'name': 'gatcha', 'options': [{'type': 2, 'name': 'timer', 'value': 'bad', 'options': [{'type': 1, 'name': 'remove'}]}]},
            {'type': 1, 'name': 'ping', 'options': [{'type': 1, 'name': 'draw'}]},
            {'type': 3, 'name': 'ping'},
            {'type': 1, 'name': 'gatcha', 'options': [{'type': 1, 'name': 'register'}]},
        ]
        for index, value in enumerate(data):
            with self.subTest(data=value):
                request = {**interaction(roles=[ADMIN_ROLE_ID]), 'data': value, 'id': str(777777777777777777 + index)}
                self.service.process(self.message(request))
                self.assertIs(self.history(request).status, Status.FAILED)
        self.discord.channel.assert_not_called()
        self.discord.post.assert_not_called()
        self.assertEqual(self.discord.reply.call_count, len(data))
        self.assertFalse(any(pk.startswith('GATCHA_HISTORY|') for pk, _ in self.fixture.store.items))

    def test_invalid_timer_values_and_target_are_not_persisted_or_applied(self):
        request = fixtures.CommandTests().timer_request()
        request['data']['options'][0]['options'][0]['options'][2]['value'] = 'secret-day'
        self.service.process(self.message(request))
        self.assertIs(self.history(request).status, Status.FAILED)
        self.assertIsNone(self.repositories.timers.find_by_guild(DEST))
        self.assertNotIn('secret-day', str(self.fixture.store.items))
        self.assertNotIn('test-token', str(self.fixture.store.items))
        self.discord.channel.assert_not_called()

    def test_envelope_extracts_minimal_fields_and_rejects_invalid_versions_types_and_times(self):
        request = interaction(name='ping')
        request['member']['user'] = {'username': 'private-user'}
        request['data']['resolved'] = {'messages': {'id': {'content': 'private-content'}}}
        message = self.message(request)
        self.assertNotIn('private-', str(message))
        invalid = [{'version': True}, {'version': 2}, {'kind': 'other'}, {'roles': 'admin'},
                   {'deadline': NOW + 841}, {'deadline': True}, {'timestamp': 1}, {'token': 'bad/token'},
                   {'source_guild_id': SOURCE}, {'data': {'type': True, 'name': 'ping'}},
                   {'data': {'type': 1, 'name': 'ping', 'options': [{'type': True, 'name': 'bad'}]}}]
        for change in invalid:
            with self.subTest(change=change), self.assertRaises(ValueError):
                decode_message({**message, **change})

    def test_ping_worker_uses_no_bot_token_gatcha_settings_or_member_mapping(self):
        request = interaction(name='ping', roles=[])
        session = Mock()
        with patch.object(runtime, 'settings', side_effect=AssertionError('gatcha settings')), \
             patch.object(runtime, 'member_mappings', side_effect=AssertionError('member mappings')), \
             patch('discord_bot.gatcha.transport.Discord.reply') as reply, \
             patch.dict(os.environ, {}, clear=True):
            service = worker_service(self.repositories, session, {SOURCE}, clock=lambda: NOW)
            service.process(self.message(request))
            service.process(self.message(request))
        session.client.assert_not_called()
        reply.assert_called_once()
        self.assertEqual(reply.call_args.args[1]['content'], 'Pong!')
        self.assertEqual(len([pk for pk, _ in self.fixture.store.items if pk.startswith('SLASH_COMMANDS_HISTORY|')]), 1)

    def test_ping_unknown_notification_retries_without_reexecuting_strategy_operation(self):
        request = interaction(name='ping')
        self.discord.reply.side_effect = UnknownDelivery('private timeout')
        with self.assertRaises(Retryable):
            self.service.process(self.message(request))
        self.assertIs(self.history(request).status, Status.NOTIFYING)
        self.discord.reply.side_effect = None
        self.service.process(self.message(request))
        self.assertIs(self.history(request).status, Status.SUCCESS)
        self.assertEqual(self.discord.reply.call_count, 2)

    def test_deadline_and_notification_retry_limit(self):
        request = interaction(name='ping')
        message = self.message(request)
        self.service.clock = lambda: NOW + 841
        self.service.notifier.clock = lambda: NOW + 841
        self.discord.reply.side_effect = Retryable('429')
        with self.assertRaises(Retryable):
            self.service.process(message)
        self.assertIs(self.history(request).status, Status.NOTIFYING)
        self.assertIs(self.history(request).completion_status, Status.EXPIRED)
        self.service.notifier.clock = lambda: NOW + 891
        self.service.process(message)
        self.discord.reply.assert_called_once()
        self.assertIs(self.history(request).status, Status.EXPIRED)
        self.assertEqual(self.history(request).result, 'notification_expired')

    def test_old_new_and_scheduled_messages_coexist_and_bad_record_is_isolated(self):
        add_work(self.fixture.store)
        old = job()
        automatic = job('auto', timer_version='v1', job_id='automatic')
        automatic.update(version=1, kind='scheduled')
        self.fixture.timer()
        messages = [old, self.message(interaction(name='ping')), automatic, {'version': 99}]
        records = [{'messageId': str(index), 'eventSource': 'aws:sqs', 'body': json.dumps(value)} for index, value in enumerate(messages)]
        with patch.object(runtime, 'aws', return_value=(self.repositories, None, None)), \
             patch('discord_bot.bootstrap.worker_service', return_value=self.service), \
             patch.dict(os.environ, ALLOWED_GUILD_IDS=SOURCE):
            self.assertEqual(worker.lambda_handler({'Records': records}, None), {'batchItemFailures': [{'itemIdentifier': '3'}]})
        self.assertEqual(self.discord.post.call_count, 2)


if __name__ == '__main__':
    unittest.main()
