"""Exercise visibility and original-response routing through the real Discord adapters."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lambda'))

from adapters.config import Config
from adapters.inbound.discord.dependencies import IntakeDependencies, InteractionDependencies
from adapters.inbound.discord.interactions import dispatch
from adapters.inbound.discord.history import history_job
from adapters.inbound.sqs.messages import prepare
from adapters.inbound.sqs.worker_input import worker_input
from adapters.outbound.discord.gateway import DiscordInteractionResponder, DiscordWorkPublisher
from adapters.outbound.discord.transport import Discord
from application.dto.command_worker_dto import CommandContext
from domain.services.gatcha_rules import ADMIN_ROLE_ID
from domain.value_objects.history_status import HistoryStatus as Status
import test_gatcha as fixtures
from test_gatcha import APP, CHANNEL, DEST, NOW, SENT, SOURCE, add_work, interaction
from worker_helpers import process


class PublicReplyTests(unittest.TestCase):
    def test_each_slash_result_and_business_error_edits_its_public_original_response(self):
        channel = lambda action, roles=(ADMIN_ROLE_ID,): interaction(roles=roles, options=[
            {'type': 2, 'name': 'channel', 'options': [{'type': 1, 'name': action}]}])
        timer = fixtures.CommandTests().timer_request()
        timer['data']['options'][0]['options'][0]['options'][0]['value'] = SOURCE
        invalid_timer = fixtures.CommandTests().timer_request(day='INVALID')
        cases = [
            (interaction(name='ping'), Status.SUCCESS, False, 'Pong!'),
            (interaction(options=[{'type': 1, 'name': 'draw'}]), Status.SUCCESS, True, None),
            (channel('add'), Status.SUCCESS, False, '登録元に追加'),
            (channel('remove'), Status.SUCCESS, False, '抽選対象から外'),
            (timer, Status.SUCCESS, False, '週1枠'),
            (interaction(roles=(ADMIN_ROLE_ID,), options=[{'type': 2, 'name': 'timer', 'options': [
                {'type': 1, 'name': 'remove', 'options': [{'type': 3, 'name': 'guild', 'value': SOURCE}]}]}]),
             Status.SUCCESS, False, None),
            (channel('add', roles=()), Status.FAILED, False, '指定管理者ロール'),
            (invalid_timer, Status.FAILED, False, '曜日'),
        ]
        for incoming, status, components, text in cases:
            with self.subTest(command=incoming['data'], status=status):
                fixture = fixtures.DeliveryTests()
                fixture.setUp()
                self.addCleanup(fixture.doCleanups)
                add_work(fixture.store)
                client = Discord('')
                fixture.service.delivery.publisher = DiscordWorkPublisher(client)
                fixture.service.notifier.responder = DiscordInteractionResponder(client)
                queue = Mock()
                config = Config(APP, b'0' * 32, frozenset({SOURCE, DEST}))
                dependencies = InteractionDependencies(IntakeDependencies(
                    lambda request, config: prepare(request, config, now=NOW),
                    lambda: fixture.repositories.slash_commands_history, queue,
                    DiscordInteractionResponder(client)))
                calls = []
                def network(host, method, path, headers, body, **kwargs):
                    calls.append((method, path, headers, json.loads(body)))
                    return (204, b'') if path.endswith('/callback') else (200, json.dumps({'id': SENT}).encode())
                with patch('adapters.outbound.discord.transport.request', side_effect=network):
                    self.assertIsNone(dispatch(incoming, config, dependencies))
                    value = queue.enqueue.call_args.args[0]
                    process(fixture.service, value)
                    process(fixture.service, value)
                self.assertEqual(len(calls), 2)
                self.assertEqual(calls[0][0], 'POST')
                self.assertEqual(calls[0][3], {'type': 5})
                method, path, headers, result = calls[1]
                self.assertEqual((method, path), ('PATCH',
                    f"/api/v10/webhooks/{APP}/{incoming['token']}/messages/@original"))
                self.assertNotIn('Authorization', headers)
                self.assertFalse(result.get('flags', 0) & 64)
                self.assertEqual('components' in result, components)
                if text is not None:
                    self.assertIn(text, result['content'])
                self.assertEqual(result['allowed_mentions'], {'parse': []})
                audit = fixture.repositories.slash_commands_history.find_by_job(history_job(incoming))
                self.assertIs(audit.status, status)
                self.assertNotIn(incoming['token'], str(fixture.store.items))

    def test_planned_draws_keep_their_own_reply_credentials(self):
        fixture = fixtures.DeliveryTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        config = Config(APP, b'', frozenset({SOURCE, DEST}))
        plans = []
        for index in range(2):
            incoming = interaction(options=[{'type': 1, 'name': 'draw'}])
            incoming.update(id=str(int(incoming['id']) + index), token=f'private-token-{index}')
            request = worker_input(prepare(incoming, config, now=NOW))
            plans.append(fixture.service.dispatcher.execute(CommandContext(
                request.job, request.command, request.action)))
        with patch.object(fixture.service.delivery, 'deliver') as deliver:
            for plan in reversed(plans):
                plan.run(Mock())
        self.assertEqual([call.args[0]['token'] for call in deliver.call_args_list],
                         ['private-token-1', 'private-token-0'])
        self.assertEqual([call.args[0]['id'] for call in deliver.call_args_list],
                         [plan.job['id'] for plan in reversed(plans)])


if __name__ == '__main__':
    unittest.main()
