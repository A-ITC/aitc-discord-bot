"""End-to-end flat command envelopes, dispatch and execution recovery."""
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lambda'))
from worker_helpers import process
import adapters.inbound.command_worker_handler as worker
from composition import command_dispatcher, interaction_dependencies, worker_service
from adapters.inbound.discord.history import history_job
from adapters.inbound.sqs.messages import prepare, decode_message
from adapters.config import Config
from adapters import aws_runtime as runtime
from domain.services.gatcha_rules import ADMIN_ROLE_ID
from domain.errors import Retryable, UnknownDelivery
from domain.value_objects.history_status import HistoryStatus as Status
from adapters.inbound.discord.interactions import dispatch, parse_interaction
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

    def test_one_flat_json_message_per_command_runs_through_execution(self):
        requests = [interaction(name='ping'), interaction(options=[{'type': 1, 'name': 'draw'}]),
            interaction(options=[{'type': 2, 'name': 'channel', 'options': [{'type': 1, 'name': 'add'}]}], roles=[ADMIN_ROLE_ID]),
            fixtures.CommandTests().timer_request(),
            {**interaction(roles=[ADMIN_ROLE_ID]), 'data': {'type': 3, 'name': 'gatcha register', 'target_id': '444444444444444440'}},
            interaction(roles=[ADMIN_ROLE_ID], options=[{'type': 2, 'name': 'timer', 'options': [
                {'type': 1, 'name': 'remove', 'options': [{'type': 3, 'name': 'guild', 'value': SOURCE}]}]}]),
            {**interaction(roles=[ADMIN_ROLE_ID]), 'data': {'type': 3, 'name': 'gatcha remove', 'target_id': '444444444444444440'}},
            interaction(roles=[ADMIN_ROLE_ID], options=[{'type': 2, 'name': 'channel', 'options': [{'type': 1, 'name': 'remove'}]}])]
        expected_names = ['ping', 'gatcha draw', 'gatcha channel add', 'gatcha timer config',
                          'gatcha register', 'gatcha timer remove', 'gatcha remove', 'gatcha channel remove']
        add_work(self.fixture.store)
        requests[3]['data']['options'][0]['options'][0]['options'][0]['value'] = SOURCE
        for index, request in enumerate(requests):
            request['id'] = str(int(request['id']) + index)
            queue = Mock()
            with patch.object(runtime, 'aws', return_value=(self.repositories, queue, None)), \
                 patch('adapters.outbound.discord.transport.Discord.acknowledge', return_value=True) as ack, \
                 patch.dict(os.environ, GATCHA_QUEUE_URL='queue'), \
                 patch('adapters.inbound.sqs.messages.time.time', return_value=NOW):
                self.assertIsNone(dispatch(request, self.config, interaction_dependencies()))
            queue.send_message.assert_called_once()
            expected_ack = {'type': 5, 'data': {'flags': 64}} if request['data']['type'] == 3 else {'type': 5}
            self.assertEqual(ack.call_args.args[1], expected_ack)
            message = json.loads(queue.send_message.call_args.kwargs['MessageBody'])
            self.assertEqual(message['data']['name'], expected_names[index])
            self.assertEqual(message['data']['type'], request['data']['type'])
            self.assertIsInstance(message['data']['options'], dict)
            if index in (0, 1, 2, 4, 6, 7):
                self.assertEqual(message['data']['options'], {})
            if index in (4, 6):
                self.assertEqual(message['data']['target_id'], request['data']['target_id'])
            if index == 5:
                self.assertEqual(message['data'], {'type': 1, 'name': 'gatcha timer remove',
                                                  'options': {'guild': SOURCE}})
            self.assertNotIn('version', message)
            self.assertEqual(message['kind'], 'command')
            self.assertNotIn('source_guild_id', message)
            self.assertNotIn('slots', str(message))
            process(self.service, message)
            self.assertIs(self.history(request).status, Status.SUCCESS)
            if index == 5:
                timer = self.repositories.timers.find_by_guild(SOURCE)
                self.assertFalse(timer.active)
                self.assertEqual(timer.version, request['id'])
            queue.send_message.assert_called_once()  # No additional send during delegation.
        self.discord.post.assert_not_called()
        self.assertEqual(self.discord.reply.call_count, len(requests))

    def test_strategy_selection_is_pure_and_uses_exact_flat_names(self):
        no_io = Mock(side_effect=AssertionError('I/O during selection'))
        tree = command_dispatcher(no_io, no_io, no_io, no_io, {SOURCE, DEST})
        expected = {
            'ping': 'PingStrategy', 'gatcha draw': 'GatchaDrawStrategy',
            'gatcha channel add': 'GatchaChannelAddStrategy',
            'gatcha channel remove': 'GatchaChannelRemoveStrategy',
            'gatcha timer config': 'GatchaTimerConfigStrategy',
            'gatcha timer remove': 'GatchaTimerRemoveStrategy',
            'gatcha register': 'GatchaRegisterStrategy', 'gatcha remove': 'GatchaRemoveStrategy',
        }
        self.assertEqual(set(tree.strategies), set(expected))
        for name, class_name in expected.items():
            self.assertEqual(type(tree.select(name)).__name__, class_name)
        from domain.errors import UnsupportedCommand
        for name in ('gatcha', 'gatcha timer', 'gatcha draw extra', 'Gatcha draw', 'gatcha  draw'):
            with self.subTest(name=name), self.assertRaises(UnsupportedCommand):
                tree.select(name)
        no_io.assert_not_called()

    def test_unsupported_commands_fail_only_in_command_history(self):
        data = [
            {'type': 1, 'name': 'gatcha'},
            {'type': 1, 'name': 'gatcha', 'options': [{'type': 1, 'name': 'auto'}]},
            {'type': 1, 'name': 'gatcha', 'options': [{'type': 2, 'name': 'channel', 'options': [{'type': 1, 'name': 'unknown'}]}]},
            {'type': 1, 'name': 'ping', 'options': [{'type': 1, 'name': 'draw'}]},
            {'type': 3, 'name': 'ping'},
            {'type': 1, 'name': 'gatcha', 'options': [{'type': 1, 'name': 'register'}]},
        ]
        for index, value in enumerate(data):
            with self.subTest(data=value):
                request = {**interaction(roles=[ADMIN_ROLE_ID]), 'data': value, 'id': str(777777777777777777 + index)}
                process(self.service, self.message(request))
                self.assertIs(self.history(request).status, Status.FAILED)
        self.discord.channel.assert_not_called()
        self.discord.post.assert_not_called()
        self.assertEqual(self.discord.reply.call_count, len(data))
        self.assertFalse(any(pk.startswith('GATCHA_HISTORY|') for pk, _ in self.fixture.store.items))

    def test_invalid_timer_values_and_target_are_not_persisted_or_applied(self):
        request = fixtures.CommandTests().timer_request()
        request['data']['options'][0]['options'][0]['options'][2]['value'] = 'secret-day'
        process(self.service, self.message(request))
        self.assertIs(self.history(request).status, Status.FAILED)
        self.assertIsNone(self.repositories.timers.find_by_guild(DEST))
        self.assertNotIn('secret-day', str(self.fixture.store.items))
        self.assertNotIn('test-token', str(self.fixture.store.items))
        self.discord.channel.assert_not_called()

    def test_envelope_extracts_minimal_fields_and_rejects_invalid_fields_types_and_times(self):
        request = interaction(name='ping')
        request['member']['user'] = {'username': 'private-user'}
        request['data']['resolved'] = {'messages': {'id': {'content': 'private-content'}}}
        message = self.message(request)
        self.assertNotIn('private-', str(message))
        invalid = [{'version': True}, {'version': 2}, {'kind': 'other'}, {'roles': 'admin'},
                   {'deadline': NOW + 841}, {'deadline': True}, {'timestamp': 1}, {'token': 'bad/token'},
                   {'source_guild_id': SOURCE}, {'data': {'type': True, 'name': 'ping', 'options': {}}},
                   {'data': {'type': 1, 'name': 'ping', 'options': [{'type': True, 'name': 'bad'}]}}]
        for change in invalid:
            with self.subTest(change=change), self.assertRaises(ValueError):
                decode_message({**message, **change})

    def test_ping_worker_uses_no_bot_token_gatcha_settings_or_member_mapping(self):
        request = interaction(name='ping', roles=[])
        session = Mock()
        with patch.object(runtime, 'settings', side_effect=AssertionError('gatcha settings')), \
             patch.object(runtime, 'member_mappings', side_effect=AssertionError('member mappings')), \
             patch('adapters.outbound.discord.transport.Discord.reply') as reply, \
             patch.dict(os.environ, {}, clear=True):
            service = worker_service(self.repositories, session, {SOURCE}, clock=lambda: NOW)
            process(service, self.message(request))
            process(service, self.message(request))
        session.client.assert_not_called()
        reply.assert_called_once()
        self.assertEqual(reply.call_args.args[1]['content'], 'Pong!')
        self.assertEqual(len([pk for pk, _ in self.fixture.store.items if pk.startswith('SLASH_COMMANDS_HISTORY|')]), 1)

    def test_ping_unknown_notification_retries_without_reexecuting_strategy_operation(self):
        request = interaction(name='ping')
        self.discord.reply.side_effect = UnknownDelivery('private timeout')
        with self.assertRaises(Retryable):
            process(self.service, self.message(request))
        self.assertIs(self.history(request).status, Status.NOTIFYING)
        self.discord.reply.side_effect = None
        process(self.service, self.message(request))
        self.assertIs(self.history(request).status, Status.SUCCESS)
        self.assertEqual(self.discord.reply.call_count, 2)

    def test_deadline_and_notification_retry_limit(self):
        request = interaction(name='ping')
        message = self.message(request)
        self.service.clock = lambda: NOW + 841
        self.service.notifier.clock = lambda: NOW + 841
        self.discord.reply.side_effect = Retryable('429')
        with self.assertRaises(Retryable):
            process(self.service, message)
        self.assertIs(self.history(request).status, Status.NOTIFYING)
        self.assertIs(self.history(request).completion_status, Status.EXPIRED)
        self.service.notifier.clock = lambda: NOW + 891
        process(self.service, message)
        self.discord.reply.assert_called_once()
        self.assertIs(self.history(request).status, Status.EXPIRED)
        self.assertEqual(self.history(request).result, 'notification_expired')

    def test_current_messages_run_and_malformed_records_are_isolated(self):
        add_work(self.fixture.store)
        old = job()
        automatic = job('auto', timer_version='v1', job_id='automatic')
        self.fixture.timer()
        draw = self.message(interaction(options=[{'type': 1, 'name': 'draw'}]))
        messages = [old, self.message(interaction(name='ping')), automatic, {'kind': 'other'}, draw]
        records = [{'messageId': str(index), 'eventSource': 'aws:sqs', 'body': json.dumps(value)} for index, value in enumerate(messages)]
        with patch.object(runtime, 'aws', return_value=(self.repositories, None, None)), \
             patch('composition.worker_service', return_value=self.service), \
             patch.dict(os.environ, ALLOWED_GUILD_IDS=SOURCE):
            self.assertEqual(worker.lambda_handler({'Records': records}, None),
                             {'batchItemFailures': [{'itemIdentifier': '0'}, {'itemIdentifier': '3'}]})
        self.assertEqual(self.discord.post.call_count, 1)

    def test_worker_rejects_missing_array_and_duplicate_dictionary_options_before_execution(self):
        message = self.message(interaction(name='ping'))
        missing = {**message, 'data': {'type': 1, 'name': 'ping'}}
        invalid_options = [[], [{'name': 'guild', 'value': SOURCE}], None]
        bodies = [json.dumps(missing)] + [json.dumps({**message, 'data': {
            **message['data'], 'options': options}}) for options in invalid_options]
        valid = json.dumps(message)
        bodies += [valid.replace('"options": {}', '"options": {"guild": "first", "guild": "second"}'),
                   valid.replace('"options": {}', '"options": {"hour": NaN}'), valid]
        records = [{'messageId': str(index), 'eventSource': 'aws:sqs', 'body': body}
                   for index, body in enumerate(bodies)]
        service = Mock()
        with patch.object(runtime, 'aws', return_value=(self.repositories, None, None)), \
             patch('composition.worker_service', return_value=service), \
             patch.dict(os.environ, ALLOWED_GUILD_IDS=SOURCE):
            self.assertEqual(worker.lambda_handler({'Records': records}, None), {'batchItemFailures': [
                {'itemIdentifier': str(index)} for index in range(len(bodies) - 1)]})
        service.execute.assert_called_once()
        self.assertEqual(service.execute.call_args.args[0].command.options, {})



if __name__ == '__main__':
    unittest.main()
