import copy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch
from botocore.exceptions import ClientError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lambda'))
import gatcha_scheduler_handler as scheduler
import gatcha_worker_handler as worker
from discord_bot.config import Config
from discord_bot.interactions import parse_interaction
from discord_bot.valueobjects.application_command_type import ApplicationCommandType
from discord_bot.valueobjects.command_option_type import CommandOptionType
from discord_bot.valueobjects.component_type import ComponentType
from discord_bot.gatcha.domain import ADMIN_ROLE_ID, candidates, source_url
from discord_bot.gatcha.command_parser import command
from discord_bot.gatcha.errors import InvalidCommand, Retryable, TooLarge, UnknownDelivery
from discord_bot.gatcha.valueobjects.history_status import HistoryStatus
from discord_bot.bootstrap import build_service as Service
from discord_bot.gatcha.repositories import GatchaRepositories, SlashCommandsHistoryRepository, GatchaHistoryRepository, WorkRepository
from discord_bot.gatcha.repositories.member_mapping_repository import MemberMappingRepository
from discord_bot.gatcha.valueobjects.member_mapping import MemberMapping
from discord_bot.gatcha.valueobjects.work import Work
from discord_bot.gatcha.valueobjects.gatcha_history import GatchaHistory
from discord_bot.gatcha.valueobjects.slash_commands_history import SlashCommandsHistory
from discord_bot.gatcha.transport import Discord, DiscordError
from discord_bot.gatcha.render import payload
from discord_bot.gatcha import runtime
from fake_dynamodb import MemoryTable

SOURCE = '222222222222222222'
DEST = '222222222222222223'
CHANNEL = '333333333333333333'
APP = '111111111111111111'
AUTHOR = '555555555555555555'
SENT = '666666666666666666'
NOW = 1000000
ORIGINAL_URL = f'https://discord.com/channels/{SOURCE}/{CHANNEL}/444444444444444444'


def history_partition(guild, source_guild, mode):
    return f'GATCHA_HISTORY|{guild}|{source_guild}|{mode}'


def posting_item(message_id, *, guild=DEST, source=SOURCE):
    return {'job_id': 'old', 'timestamp': 0, 'guild_id': guild, 'channel_id': CHANNEL,
            'source_guild_id': source, 'mode': 'MANUAL', 'message_id': message_id, 'status': 'SUCCESS'}


def history_key(job):
    action = job['action']['sub_command']
    pk = (history_partition(job['guild_id'], job['source_guild_id'], 'AUTO' if action == 'auto' else 'MANUAL')
          if action in ('draw', 'auto') else f"SLASH_COMMANDS_HISTORY|{job['guild_id']}")
    return {'PK': pk, 'SK': f"{job['timestamp']:016d}|{job['id']}"}


def interaction(name='gatcha', options=None, *, guild=SOURCE, roles=()):
    return {'id': '777777777777777777', 'type': 2, 'application_id': APP,
            'guild_id': guild, 'channel_id': CHANNEL, 'token': 'test-token',
            'member': {'roles': list(roles)},
            'data': {'type': 1, 'name': name, 'options': options or []}}


def job(action='draw', job_id='job1', guild=DEST, **extra):
    value = {'id': job_id, 'action': {'command': 'gatcha', 'sub_command': action.replace('_', ' ')},
            'guild_id': guild, 'channel_id': CHANNEL,
            'source_guild_id': SOURCE, 'timestamp': NOW * 1000,
            'created_at': NOW, 'deadline': NOW + 300, 'args': {}, 'token': 'test-token',
            'application_id': APP, **extra}
    if action == 'auto':
        value.pop('token', None)
        value.pop('application_id', None)
    if value['deadline'] < value['created_at']:
        value['created_at'] = value['deadline']
    return value


def add_work(store, i=0, *, source=SOURCE, channel=CHANNEL, active=True):
    message_id = str(444444444444444440 + i)
    store.put(f'WORKS|{source}', f'{channel}|{message_id}', message_id=message_id,
              channel_id=channel, active=active)
    return message_id


class CommandTests(unittest.TestCase):
    """gatchaのコマンド入力と権限・選択肢の検証を確認する。
    管理操作の実行条件、曜日・時刻・登録元の変換、受付経路を検証する。
    外部依存は差し替え、キューやDiscordへ実際の操作を行わない。"""
    def test_draw_and_timer_offer_only_aitc_and_resolve_it_to_source_guild(self):
        definition = json.loads((Path(__file__).resolve().parents[1] / 'commands/gatcha.json').read_text(encoding='utf-8'))
        draw = next(option for option in definition['options'] if option['name'] == 'draw')
        self.assertEqual(draw['options'][0]['choices'], [{'name': 'AITC', 'value': 'aitc'}])
        for action in ('draw', 'timer'):
            for server in ({'type': 3, 'name': 'server', 'value': 'aitc'},
                           {'type': 3, 'name': 'server', 'value': 'unknown'},
                           {'type': 4, 'name': 'server', 'value': 'aitc'}):
                request = (interaction(options=[{'type': 1, 'name': 'draw', 'options': [server]}])
                           if action == 'draw' else self.timer_request())
                if action == 'timer':
                    request['data']['options'][0]['options'][0]['options'].append(server)
                with self.subTest(action=action, server=server):
                    if server['type'] == 3 and server['value'] == 'aitc':
                        value = command(request, SOURCE, {SOURCE, DEST}, NOW)
                        self.assertEqual(value['source_guild_id'], SOURCE)
                        self.assertNotIn('server', value['args'])
                    else:
                        with self.assertRaises(InvalidCommand):
                            command(request, SOURCE, {SOURCE, DEST}, NOW)

    def test_repeated_intake_preserves_history_key_even_when_clock_advances(self):
        request = interaction(options=[{'type': 1, 'name': 'draw'}], guild=DEST)
        first = command(request, SOURCE, {SOURCE, DEST}, NOW)
        retry = command(request, SOURCE, {SOURCE, DEST}, NOW + 5)
        self.assertEqual(history_key(first), history_key(retry))
        self.assertEqual(first['timestamp'], (int(request['id']) >> 22) + 1420070400000)
        other = copy.deepcopy(request)
        other['id'] = str(int(request['id']) + 1)
        self.assertNotEqual(history_key(first), history_key(command(other, SOURCE, {SOURCE, DEST}, NOW)))

    def test_draw_is_open_to_all_allowed_guild_members(self):
        value = command(interaction(options=[{'type': 1, 'name': 'draw'}], guild=DEST), SOURCE, {SOURCE, DEST}, NOW)
        self.assertEqual(value['action'], {'command': 'gatcha', 'sub_command': 'draw'})

    def test_management_requires_exact_role_and_source_guild(self):
        options = [{'type': 2, 'name': 'channel', 'options': [{'type': 1, 'name': 'add'}]}]
        for guild, roles in ((SOURCE, ()), (DEST, (ADMIN_ROLE_ID,))):
            with self.subTest(guild=guild), self.assertRaises(InvalidCommand):
                command(interaction(options=options, guild=guild, roles=roles), SOURCE, {SOURCE, DEST}, NOW)
        value = command(interaction(options=options, roles=(ADMIN_ROLE_ID,)), SOURCE, {SOURCE, DEST}, NOW)
        self.assertEqual(value['action'], {'command': 'gatcha', 'sub_command': 'channel add'})

    def test_context_commands_have_the_same_role_check(self):
        request = interaction(roles=(ADMIN_ROLE_ID,))
        request['data'] = {'type': 3, 'name': 'gatcha register', 'target_id': '444444444444444444'}
        self.assertEqual(command(request, SOURCE, {SOURCE}, NOW)['action'],
                         {'command': 'gatcha', 'sub_command': 'register'})
        request['member']['roles'] = []
        with self.assertRaises(InvalidCommand):
            command(request, SOURCE, {SOURCE}, NOW)

    def timer_request(self, day='MON', hour=9):
        options = [
            {'type': 3, 'name': 'guild', 'value': DEST},
            {'type': 3, 'name': 'channel', 'value': CHANNEL},
            {'type': 3, 'name': 'day', 'value': day},
            {'type': 4, 'name': 'hour', 'value': hour},
        ]
        return interaction(options=[{'type': 2, 'name': 'timer', 'options': [
            {'type': 1, 'name': 'config', 'options': options}]}], roles=(ADMIN_ROLE_ID,))

    def test_timer_choices_cover_each_weekday_and_whole_hour(self):
        definition = json.loads((Path(__file__).resolve().parents[1] / 'commands/gatcha.json').read_text(encoding='utf-8'))
        timer = next(group for group in definition['options'] if group['name'] == 'timer')
        config = next(action for action in timer['options'] if action['name'] == 'config')
        options = {option['name']: option for option in config['options']}
        self.assertEqual(set(options), {'guild', 'channel', 'day', 'hour', 'server'})
        self.assertTrue(all(options[name]['required'] for name in ('guild', 'channel', 'day', 'hour')))
        self.assertEqual(options['server']['choices'], [{'name': 'AITC', 'value': 'aitc'}])
        self.assertFalse(options['server'].get('required', False))
        self.assertEqual(options['day']['type'], 3)
        self.assertEqual(options['hour']['type'], 4)
        self.assertEqual(options['day']['choices'], [
            {'name': label, 'value': day} for label, day in zip(
                ['月曜', '火曜', '水曜', '木曜', '金曜', '土曜', '日曜'],
                ['MON', 'TUE', 'WED', 'THU', 'FRI', 'SAT', 'SUN'])])
        self.assertEqual(options['hour']['choices'], [
            {'name': f'{hour:02d}:00', 'value': hour} for hour in range(24)])
        for day_index, choice in enumerate(options['day']['choices']):
            for hour_choice in options['hour']['choices']:
                with self.subTest(day=choice['value'], hour=hour_choice['value']):
                    result = command(self.timer_request(choice['value'], hour_choice['value']), SOURCE, {SOURCE, DEST}, NOW)
                    self.assertEqual(result['action'], {'command': 'gatcha', 'sub_command': 'timer config'})
                    self.assertEqual(result['args'], {'guild': DEST, 'channel': CHANNEL,
                                     'slots': [{'day': day_index, 'hour': hour_choice['value']}]})

    def test_timer_rejects_invalid_choices_and_option_types(self):
        invalid = [('day', value) for value in ('MON,FRI', 'UNKNOWN', '', None, 0)]
        invalid += [('hour', value) for value in (-1, 24, '09', '09:30', 9.5, True, None)]
        for name, value in invalid:
            with self.subTest(name=name, value=value), self.assertRaises(InvalidCommand):
                command(self.timer_request(**{name: value}), SOURCE, {SOURCE, DEST}, NOW)
        request = self.timer_request()
        request['data']['options'][0]['options'][0]['options'][-1]['type'] = 3
        with self.assertRaises(InvalidCommand):
            command(request, SOURCE, {SOURCE, DEST}, NOW)

    def test_timer_accepts_value_objects_from_the_interaction_parser(self):
        parsed = parse_interaction(json.dumps(self.timer_request()).encode())
        self.assertIs(parsed['data']['type'], ApplicationCommandType.CHAT_INPUT)
        self.assertIs(parsed['data']['options'][0]['type'], CommandOptionType.SUB_COMMAND_GROUP)
        result = command(parsed, SOURCE, {SOURCE, DEST}, NOW)
        self.assertEqual(result['args']['slots'], [{'day': 0, 'hour': 9}])
        self.assertEqual(json.loads(json.dumps(result))['action'], {'command': 'gatcha', 'sub_command': 'timer config'})

    def test_command_type_validation_cannot_be_bypassed_with_bools_or_floats(self):
        for value in (True, 1.0, '1', None, 99):
            for level in ('command', 'group', 'subcommand', 'argument'):
                request = self.timer_request()
                targets = [request['data']]
                targets.append(targets[-1]['options'][0])
                targets.append(targets[-1]['options'][0])
                targets.append(targets[-1]['options'][0])
                targets[('command', 'group', 'subcommand', 'argument').index(level)]['type'] = value
                with self.subTest(level=level, value=value), self.assertRaises(InvalidCommand):
                    command(request, SOURCE, {SOURCE, DEST}, NOW)

    def test_timer_requires_both_choices_and_rejects_legacy_schedule(self):
        for name in ('day', 'hour'):
            request = self.timer_request()
            options = request['data']['options'][0]['options'][0]['options']
            options[:] = [option for option in options if option['name'] != name]
            with self.subTest(missing=name), self.assertRaises(InvalidCommand):
                command(request, SOURCE, {SOURCE, DEST}, NOW)
        request = self.timer_request()
        request['data']['options'][0]['options'][0]['options'][2:] = [
            {'type': 3, 'name': 'schedule', 'value': 'MON@09,FRI@18'}]
        with self.assertRaises(InvalidCommand):
            command(request, SOURCE, {SOURCE, DEST}, NOW)

    def test_timer_choices_still_require_source_guild_role_and_allowed_destination(self):
        requests = [self.timer_request() for _ in range(3)]
        requests[0]['member']['roles'] = []
        requests[1]['guild_id'] = DEST
        requests[2]['data']['options'][0]['options'][0]['options'][0]['value'] = '999999999999999999'
        for request in requests:
            with self.subTest(request=request['data']), self.assertRaises(InvalidCommand):
                command(request, SOURCE, {SOURCE, DEST}, NOW)

    def test_history_threshold_is_ten_and_disabled_channels_do_not_count(self):
        works = [Work(message_id=str(i), channel_id=CHANNEL, active=True) for i in range(11)]
        recent = [str(i) for i in range(10)]
        self.assertEqual(len(candidates(works[:10], {CHANNEL}, recent)), 10)
        self.assertEqual([w.message_id for w in candidates(works, {CHANNEL}, recent)], ['10'])
        self.assertEqual(candidates(works, set(), recent), [])

    def test_intake_defers_public_draw_and_delays_worker_until_ack(self):
        from discord_bot.bootstrap import interaction_dependencies
        from discord_bot.interactions import dispatch
        request = interaction(options=[{'type': 1, 'name': 'draw'}])
        queue = Mock()
        with patch.object(runtime, 'settings', return_value=(SOURCE, 'https://a-i-t-c.com')), \
             patch.object(runtime, 'aws', return_value=(GatchaRepositories(table=MemoryTable()), queue, None)), \
             patch('discord_bot.gatcha.transport.Discord.acknowledge', return_value=True) as callback, \
             patch.dict(os.environ, GATCHA_QUEUE_URL='queue'):
            result = dispatch(request, Config(APP, b'0' * 32, frozenset({SOURCE})), interaction_dependencies())
        self.assertIsNone(result)
        self.assertEqual(callback.call_args.args[1], {'type': 5, 'data': {'flags': 0}})
        self.assertEqual(queue.send_message.call_args.kwargs['DelaySeconds'], 3)

    def test_signed_http_gatcha_call_reaches_queue(self):
        from test_interactions import interactions, event_for
        queue = Mock()
        request = interaction(options=[{'type': 1, 'name': 'draw'}])
        with patch.object(runtime, 'settings', return_value=(SOURCE, 'https://a-i-t-c.com')), \
             patch.object(runtime, 'aws', return_value=(GatchaRepositories(table=MemoryTable()), queue, None)), \
             patch('discord_bot.gatcha.transport.request', return_value=(204, b'')) as network, \
             patch.dict(os.environ, GATCHA_QUEUE_URL='queue'):
            response = interactions.lambda_handler(event_for(request), Mock(aws_request_id='request'))
        self.assertEqual(response['statusCode'], 202)
        self.assertEqual(response['body'], '')
        self.assertEqual(network.call_args.args[1:3], ('POST', f"/api/v10/interactions/{request['id']}/{request['token']}/callback"))
        self.assertEqual(queue.send_message.call_count, 1)


class DeliveryTests(unittest.TestCase):
    """作品の抽選・公開配信・管理操作と、その復旧動作を検証する。
    候補の除外、設定世代、重複ジョブ、履歴確定と障害時の挙動を確認する。
    保存先・時計・抽選・Discordを差し替え、結果を再現可能にする。"""
    def setUp(self):
        self.store = MemoryTable()
        self.repositories = GatchaRepositories(table=self.store)
        self.store.put(f'SOURCES|{SOURCE}', CHANNEL, channel_id=CHANNEL, active=True)
        self.discord, self.lookup = Mock(), Mock()
        self.discord.channel.side_effect = lambda channel: {'id': channel, 'guild_id': SOURCE, 'type': 0}
        self.discord.message.side_effect = lambda channel, message: {
            'id': message, 'channel_id': channel, 'content': '最新の作品本文', 'attachments': [],
            'timestamp': '2026-01-01T00:00:00Z',
            'author': {'id': AUTHOR, 'username': 'alice', 'avatar': None}}
        self.discord.attachments.return_value = []
        self.discord.guild_member.return_value = None
        self.discord.reply.return_value = self.discord.post.return_value = {'id': SENT}
        self.lookup.resolve.return_value = 'alice'
        self.service = Service(self.repositories, self.discord, self.lookup, SOURCE, {SOURCE, DEST}, 'https://a-i-t-c.com', clock=lambda: NOW, choose_work=lambda values: values[0])

    def state(self, identifier='job1'):
        records = [value for value in self.store.items.values() if value.get('job_id') == identifier
                   and (value['PK'].startswith('GATCHA_HISTORY|') or value['action']['sub_command'] != 'draw')]
        self.assertEqual(len(records), 1)
        self.assertFalse(any(pk.startswith('JOB#') for pk, _ in self.store.items))
        return records[0]['status']

    def history(self, mode='MANUAL', guild=DEST, source=SOURCE):
        return self.store.query_items(history_partition(guild, source, mode), latest=10, status='SUCCESS')

    def timer(self, version='v1'):
        self.store.put('TIMERS', f'GUILD#{DEST}', guild_id=DEST, channel_id=CHANNEL,
                       source_guild_id=SOURCE, version=version, slots=[{'day': 0, 'hour': 9}])

    def test_duplicate_job_posts_and_records_history_only_once(self):
        add_work(self.store)
        self.service.process(job())
        self.service.process(job())
        self.assertEqual(self.discord.reply.call_count, 1)
        history = self.history()
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]['posted_message_id'], SENT)
        self.assertEqual(self.state(), 'SUCCESS')

    def test_all_active_channels_contribute_each_registered_active_work_once(self):
        other_channel, disabled_channel = str(int(CHANNEL) + 1), str(int(CHANNEL) + 2)
        self.store.put(f'SOURCES|{SOURCE}', other_channel, channel_id=other_channel, active=True)
        self.store.put(f'SOURCES|{SOURCE}', disabled_channel, channel_id=disabled_channel, active=False)
        expected = [add_work(self.store), add_work(self.store, 1), add_work(self.store, 2, channel=other_channel)]
        add_work(self.store, 3, channel=disabled_channel)
        add_work(self.store, 4, active=False)
        add_work(self.store, 5, channel=str(int(CHANNEL) + 3))
        other_source = str(int(SOURCE) + 10)
        self.store.put(f'SOURCES|{other_source}', CHANNEL, channel_id=CHANNEL, active=True)
        add_work(self.store, 6, source=other_source)
        with patch.object(self.service.delivery, 'choose_work', side_effect=lambda values: values[0]) as choose_work:
            self.service.process(job())
        choices = choose_work.call_args.args[0]
        self.assertCountEqual([work.message_id for work in choices], expected)
        self.assertEqual(self.discord.message.call_count, 1)

    def test_selected_source_controls_work_lookup_channel_validation_and_url(self):
        other_source = str(int(SOURCE) + 10)
        self.store.put(f'SOURCES|{other_source}', CHANNEL, channel_id=CHANNEL, active=True)
        identifier = add_work(self.store, 1, source=other_source)
        add_work(self.store)
        self.discord.channel.side_effect = lambda channel: {'id': channel, 'guild_id': other_source, 'type': 0}
        self.service.process(job(source_guild_id=other_source))
        history = self.history(source=other_source)[0]
        self.assertEqual(history['message_id'], identifier)
        self.assertEqual(history['source_url'], source_url(other_source, CHANNEL, identifier))
        self.discord.guild_member.assert_called_once_with(other_source, AUTHOR)
        heading = self.discord.reply.call_args.args[1]['components'][0]['components'][0]['components'][0]['content']
        self.assertEqual(heading, f'# ✉️ AITC 作品ランダムガチャ 🎲\n🎲ガチャ結果\naliceさん (<@{AUTHOR}>) からの投稿\n'
                                 f'https://discord.com/channels/{other_source}/{CHANNEL}/{identifier}')
        self.assertEqual(self.history(), [])

    def test_original_guild_nickname_is_used_in_the_delivered_work(self):
        add_work(self.store)
        self.discord.guild_member.return_value = {'nick': 'AITCの名前'}
        self.service.process(job())
        self.discord.guild_member.assert_called_once_with(SOURCE, AUTHOR)
        heading = self.discord.reply.call_args.args[1]['components'][0]['components'][0]['components'][0]['content']
        self.assertIn(f'\n🎲ガチャ結果\nAITCの名前さん (<@{AUTHOR}>) からの投稿\n', heading)
        self.assertEqual(self.state(), 'SUCCESS')

    def test_temporary_guild_member_failure_retries_before_sending(self):
        add_work(self.store)
        self.discord.guild_member.side_effect = Retryable('member_lookup')
        with self.assertRaises(Retryable):
            self.service.process(job())
        self.assertEqual(self.state(), 'RETRY')
        self.discord.reply.assert_not_called()

    def test_other_sources_and_destinations_do_not_exclude_current_works(self):
        ids = [add_work(self.store, i) for i in range(11)]
        for guild, source in ((DEST, str(int(SOURCE) + 10)), (SOURCE, SOURCE)):
            for i, identifier in enumerate(ids[:10]):
                self.store.put(history_partition(guild, source, 'MANUAL'), f'{i:016d}|old',
                               **posting_item(identifier, guild=guild, source=source))
        self.service.process(job())
        self.assertEqual(self.history()[0]['message_id'], ids[0])

    def test_failed_and_incomplete_attempts_do_not_count_as_recent_successes(self):
        ids = [add_work(self.store, i) for i in range(11)]
        pk = history_partition(DEST, SOURCE, 'MANUAL')
        for i, status in enumerate(('FAILED', 'UNKNOWN', 'EXPIRED', 'SKIPPED', 'RETRY', 'RUNNING', 'SENDING', 'DELIVERED')):
            self.store.put(pk, f'{i:016d}|old', message_id=ids[0], status=status)
        self.service.process(job())
        self.assertEqual(self.history()[0]['message_id'], ids[0])

    def test_success_metadata_and_state_share_one_item_with_immutable_creation_time(self):
        identifier = add_work(self.store)
        self.service.clock = self.service.delivery.clock = lambda: NOW + 30
        self.service.process(job())
        record = self.store.get_job(job())
        self.assertEqual(record['timestamp'], NOW * 1000)
        self.assertEqual(record['SK'], f'{NOW * 1000:016d}|job1')
        self.assertEqual(record['posted_timestamp_ms'], (NOW + 30) * 1000)
        self.assertEqual(record['source_channel_id'], CHANNEL)
        self.assertEqual(record['source_url'], source_url(SOURCE, CHANNEL, identifier))
        self.assertEqual(record['status'], 'SUCCESS')
        self.assertNotIn('history', record)
        self.assertNotIn('token', record)
        self.assertNotIn('test-token', str(self.store.items))

    def test_slash_commands_history_is_separate_idempotent_and_has_no_token(self):
        request = job('channel_add', guild=SOURCE)
        self.service.process(request)
        self.service.process(request)
        self.assertEqual(self.discord.reply.call_count, 1)
        record = self.store.get_job(request)
        self.assertEqual(record['PK'], f'SLASH_COMMANDS_HISTORY|{SOURCE}')
        self.assertEqual(record['action'], {'command': 'gatcha', 'sub_command': 'channel add'})
        self.assertEqual(record['status'], 'SUCCESS')
        self.assertNotIn('token', record)
        self.assertEqual(self.history(), [])

    def test_worker_reads_status_from_history_and_does_not_repeat_a_delivered_job(self):
        add_work(self.store)
        session = Mock()
        session.client.return_value.get_parameter.return_value = {'Parameter': {'Type': 'SecureString', 'Value': 'bot-token'}}
        event = {'Records': [{'messageId': 'sqs-id', 'eventSource': 'aws:sqs', 'body': json.dumps(job())}]}
        with patch.object(runtime, 'settings', return_value=(SOURCE, 'https://a-i-t-c.com')), \
             patch.object(runtime, 'aws', return_value=(self.repositories, None, session)), \
             patch('discord_bot.gatcha.transport.Discord', return_value=self.discord), \
             patch.object(runtime, 'member_mappings', return_value=self.lookup), \
             patch('discord_bot.bootstrap.build_service', side_effect=lambda *args, **kwargs: Service(*args, clock=lambda: NOW)), \
             patch.dict(os.environ, ALLOWED_GUILD_IDS=f'{SOURCE},{DEST}', BOT_TOKEN_PARAMETER_NAME='/bot/token'):
            for _ in range(2):
                self.assertEqual(worker.lambda_handler(event, None), {'batchItemFailures': []})
        self.assertEqual(self.discord.reply.call_count, 1)
        self.assertEqual(self.store.get_job(job())['status'], 'SUCCESS')

    def test_manual_and_automatic_histories_are_independent(self):
        ids = [add_work(self.store, i) for i in range(11)]
        for i, identifier in enumerate(ids[:10]):
            self.store.put(history_partition(DEST, SOURCE, 'MANUAL'), f'{i:016d}|old', **posting_item(identifier))
        self.timer()
        self.service.process(job('auto', timer_version='v1'))
        self.assertEqual(self.history('AUTO')[0]['message_id'], ids[0])
        self.service.process(job(job_id='manual'))
        self.assertEqual(self.history()[0]['message_id'], ids[10])

    def test_manual_draws_can_run_repeatedly_at_the_same_time_in_different_channels(self):
        add_work(self.store)
        self.service.clock = self.service.delivery.clock = Mock(return_value=NOW + 0.25)
        for index in range(3):
            identifier = f'user-{index}'
            self.service.process(job(job_id=identifier, channel_id=str(int(CHANNEL) + index)))
            self.assertEqual(self.state(identifier), 'SUCCESS')
        self.assertEqual(len(self.history()), 3)
        self.assertEqual(self.discord.reply.call_count, 3)
        self.assertFalse(any(pk.startswith('COOLDOWN#') for pk, _ in self.store.items))

    def test_legacy_manual_cooldown_records_do_not_block_draws(self):
        add_work(self.store)
        self.store.put(f'COOLDOWN#{DEST}', 'MANUAL', nextAt=NOW + 3600, jobId='old-job')
        self.service.process(job())
        self.assertEqual(len(self.history()), 1)
        self.assertEqual(self.state(), 'SUCCESS')
        self.assertEqual(self.store.get(f'COOLDOWN#{DEST}', 'MANUAL')['jobId'], 'old-job')

    def test_deleted_message_is_retained_disabled_and_redrawn(self):
        first, second = add_work(self.store), add_work(self.store, 1)
        normal = self.discord.message.side_effect
        self.discord.message.side_effect = lambda channel, identifier: (_ for _ in ()).throw(DiscordError(404, 10008)) if identifier == first else normal(channel, identifier)
        self.service.process(job())
        self.assertFalse(self.store.get(f'WORKS|{SOURCE}', f'{CHANNEL}|{first}')['active'])
        self.assertEqual(self.history()[0]['message_id'], second)

    def test_deleted_work_reduces_live_count_and_releases_recent_history_at_ten_works(self):
        identifiers = [add_work(self.store, i) for i in range(11)]
        for i, identifier in enumerate(identifiers[:10]):
            self.store.put(history_partition(DEST, SOURCE, 'MANUAL'), f'{i:016d}|old', **posting_item(identifier))
        normal = self.discord.message.side_effect
        self.discord.message.side_effect = lambda channel, identifier: (
            (_ for _ in ()).throw(DiscordError(404, 10008)) if identifier == identifiers[10] else normal(channel, identifier))
        with patch.object(self.service.delivery, 'choose_work', side_effect=lambda values: values[0]):
            self.service.process(job())
        self.assertEqual(self.state(), 'SUCCESS')
        self.assertEqual(self.discord.message.call_count, 2)
        self.assertFalse(self.store.get(f'WORKS|{SOURCE}', f'{CHANNEL}|{identifiers[10]}')['active'])
        self.assertEqual(self.history()[0]['message_id'], identifiers[0])

    def test_oversize_is_only_skipped_for_this_draw(self):
        first, second = add_work(self.store), add_work(self.store, 1)
        self.discord.attachments.side_effect = [TooLarge(), []]
        self.service.process(job())
        self.assertTrue(self.store.get(f'WORKS|{SOURCE}', f'{CHANNEL}|{first}')['active'])
        self.assertEqual(self.history()[0]['message_id'], second)

    def test_retry_rechecks_a_previously_skipped_work_without_persisting_skip_ids(self):
        first = add_work(self.store)
        add_work(self.store, 1)
        normal = self.discord.message.side_effect
        self.discord.message.side_effect = lambda channel, identifier: (
            {**normal(channel, identifier), 'content': ''} if identifier == first else normal(channel, identifier))
        self.discord.attachments.side_effect = [Retryable(), []]
        with self.assertRaises(Retryable):
            self.service.process(job())
        self.assertEqual(self.state(), 'RETRY')
        self.assertNotIn('skipped', self.store.get_job(job()))
        self.discord.message.side_effect = normal
        self.service.process(job())
        self.assertEqual(self.history()[0]['message_id'], first)
        self.assertNotIn('action', self.store.get_job(job()))
        self.assertNotIn('skipped', self.store.get_job(job()))
        self.discord.reply.assert_called_once()

    def test_send_rejection_for_size_redraws_without_persistent_disabling(self):
        first, second = add_work(self.store), add_work(self.store, 1)
        self.discord.reply.side_effect = [TooLarge(), {'id': SENT}]
        self.service.process(job())
        self.assertEqual(self.history()[0]['message_id'], second)
        self.assertTrue(self.store.get(f'WORKS|{SOURCE}', f'{CHANNEL}|{first}')['active'])

    def test_unknown_delivery_is_never_resent_or_added_to_success_history(self):
        add_work(self.store)
        self.discord.reply.side_effect = UnknownDelivery()
        self.service.process(job())
        self.service.process(job())
        self.assertEqual(self.discord.reply.call_count, 1)
        self.assertEqual(self.state(), 'UNKNOWN')
        self.assertEqual(self.history(), [])
        record = self.store.get_job(job())
        self.assertEqual(record['PK'], history_partition(DEST, SOURCE, 'MANUAL'))
        self.assertEqual(record['status'], 'UNKNOWN')
        self.assertNotIn('posted_message_id', record)

    def test_worker_interrupted_during_send_becomes_unknown_after_lease(self):
        self.store.update_job(job(), status=HistoryStatus.SENDING, leaseUntil=NOW - 1)
        self.service.process(job())
        self.assertEqual(self.state(), 'UNKNOWN')
        self.discord.reply.assert_not_called()

    def test_completed_send_recovers_history_after_storage_failure_without_resend(self):
        add_work(self.store)
        complete = self.repositories.gatcha_history.complete_delivery
        self.repositories.gatcha_history.complete_delivery = Mock(side_effect=[Retryable(), None])
        with self.assertRaises(Retryable):
            self.service.process(job())
        # DELIVERED is recoverable and must never be changed back to RETRY.
        self.assertEqual(self.state(), 'DELIVERED')
        self.repositories.gatcha_history.complete_delivery = complete
        self.service.process(job())
        self.assertEqual(self.discord.reply.call_count, 1)
        self.assertEqual(len(self.history()), 1)

    def test_auto_deadline_and_timer_change_prevent_late_or_stale_posts(self):
        add_work(self.store)
        self.timer('new')
        self.service.process(job('auto', timer_version='old'))
        self.assertEqual(self.state(), 'SKIPPED')
        self.service.process(job('auto', job_id='late', timer_version='new', deadline=NOW - 1))
        self.assertEqual(self.state('late'), 'EXPIRED')
        self.discord.post.assert_not_called()

    def test_changing_timer_source_while_preparing_work_prevents_delivery(self):
        add_work(self.store)
        self.timer()
        def change_source(*args):
            self.store.items['TIMERS', f'GUILD#{DEST}']['source_guild_id'] = str(int(SOURCE) + 10)
            return []
        self.discord.attachments.side_effect = change_source
        self.service.process(job('auto', timer_version='v1'))
        self.assertEqual(self.state(), 'SKIPPED')
        self.discord.post.assert_not_called()

    def test_channel_removal_preserves_registered_works(self):
        identifier = add_work(self.store)
        self.store.put(f'SOURCES|{SOURCE}', CHANNEL, channel_id=CHANNEL, active=False)
        self.service.process(job())
        self.assertEqual(self.state(), 'FAILED')
        self.assertTrue(self.store.get(f'WORKS|{SOURCE}', f'{CHANNEL}|{identifier}')['active'])

    def test_threads_cannot_be_registered_as_sources(self):
        self.discord.channel.return_value = {'id': CHANNEL, 'guild_id': SOURCE, 'type': 11}
        self.discord.channel.side_effect = None
        self.service.process(job('channel_add', guild=SOURCE))
        self.assertEqual(self.state(), 'FAILED')

    def test_missing_web_member_still_delivers_work_without_profile_button(self):
        add_work(self.store)
        self.lookup.resolve.return_value = None
        self.service.process(job())
        outgoing = self.discord.reply.call_args.args[1]
        self.assertEqual(len(outgoing['components'][0]['components']), 4)
        self.assertEqual(outgoing['components'][0]['components'][-1]['content'], '-# 元の投稿日時：<t:1767225600:f>')
        self.assertEqual(self.state(), 'SUCCESS')

    def test_master_table_failure_retries_before_posting_and_recovery_uses_the_mapping(self):
        add_work(self.store)
        master = MemoryTable()
        repository = MemberMappingRepository(table=master)
        repository.save(MemberMapping(AUTHOR, 'alice'))
        self.service.delivery.preparer.lookup = repository
        with patch.object(master, 'get_item', side_effect=ClientError({'Error': {'Code': 'AccessDeniedException'}}, 'GetItem')):
            with self.assertRaises(ClientError):
                self.service.process(job())
        self.assertEqual(self.state(), 'RETRY')
        self.discord.reply.assert_not_called()
        self.service.process(job())
        self.assertEqual(self.state(), 'SUCCESS')
        outgoing = self.discord.reply.call_args.args[1]
        self.assertTrue(outgoing['components'][0]['components'][-1]['accessory']['url'].endswith('profile?id=alice'))

    def test_timer_config_replaces_all_slots_and_timer_remove_stops_it(self):
        self.discord.channel.side_effect = lambda channel: {'id': channel, 'guild_id': DEST, 'type': 0}
        self.store.put('TIMERS', f'GUILD#{DEST}', guild_id=DEST, channel_id=CHANNEL,
                       version='old', slots=[{'day': 0, 'hour': 9}, {'day': 4, 'hour': 18}])
        slots = [{'day': 6, 'hour': 23}]
        self.service.process(job('timer_config', guild=SOURCE, args={'guild': DEST, 'channel': CHANNEL, 'slots': slots}))
        configured = self.store.get('TIMERS', f'GUILD#{DEST}')
        self.assertEqual(configured['slots'], slots)
        self.assertEqual(configured['version'], 'job1')
        self.assertEqual(configured['source_guild_id'], SOURCE)
        self.assertIn('週1枠', self.discord.reply.call_args.args[1]['content'])
        self.service.process(job('timer_remove', job_id='remove', guild=SOURCE, args={'guild': DEST}))
        self.assertFalse(self.store.get('TIMERS', f'GUILD#{DEST}')['active'])
        self.assertNotIn('slots', self.store.get('TIMERS', f'GUILD#{DEST}'))

    def test_register_requires_channel_allowlist_and_url_is_built_at_delivery(self):
        identifier = '444444444444444444'
        self.service.process(job('register', guild=SOURCE, args={'message_id': identifier}))
        work = self.store.get(f'WORKS|{SOURCE}', f'{CHANNEL}|{identifier}')
        self.assertTrue(work['active'])
        self.assertNotIn('source_url', work)
        self.store.put(f'SOURCES|{SOURCE}', CHANNEL, channel_id=CHANNEL, active=False)
        self.service.process(job('register', job_id='denied', guild=SOURCE, args={'message_id': identifier}))
        self.assertEqual(self.state('denied'), 'FAILED')

    def test_busy_guild_is_retried_before_preparing_delivery(self):
        self.repositories.delivery_locks.acquire(DEST, SOURCE, 'MANUAL', 'another-job', NOW)
        with self.assertRaises(Retryable):
            self.service.process(job())
        self.assertEqual(self.state(), 'RETRY')
        self.discord.message.assert_not_called()
        self.discord.reply.assert_not_called()

    def test_temporary_read_failure_retries_without_disabling_work(self):
        identifier = add_work(self.store)
        self.discord.message.side_effect = Retryable('read timeout')
        with self.assertRaises(Retryable):
            self.service.process(job())
        self.assertTrue(self.store.get(f'WORKS|{SOURCE}', f'{CHANNEL}|{identifier}')['active'])
        self.assertEqual(self.state(), 'RETRY')
        self.discord.reply.assert_not_called()

    def test_empty_or_unreadable_content_does_not_publish_header_only(self):
        add_work(self.store)
        self.discord.message.side_effect = lambda channel, identifier: {'id': identifier, 'content': '', 'attachments': []}
        self.service.process(job())
        self.assertEqual(self.history(), [])
        self.assertNotIn('components', self.discord.reply.call_args.args[1])

    def test_older_queued_config_cannot_restore_a_removed_timer(self):
        self.service.process(job('timer_remove', job_id='777777777777777779', guild=SOURCE, args={'guild': DEST}))
        self.discord.channel.side_effect = lambda channel: {'id': channel, 'guild_id': DEST, 'type': 0}
        self.service.process(job('timer_config', job_id='777777777777777778', guild=SOURCE,
                                 args={'guild': DEST, 'channel': CHANNEL, 'slots': [{'day': 0, 'hour': 9}]}))
        self.assertFalse(self.store.get('TIMERS', f'GUILD#{DEST}')['active'])

    def test_older_channel_add_cannot_undo_newer_channel_removal(self):
        self.service.process(job('channel_remove', job_id='777777777777777779', guild=SOURCE))
        self.service.process(job('channel_add', job_id='777777777777777778', guild=SOURCE))
        self.assertFalse(self.store.get(f'SOURCES|{SOURCE}', CHANNEL)['active'])

    def test_remove_before_queued_register_keeps_work_excluded(self):
        identifier = '444444444444444444'
        self.service.process(job('remove', job_id='777777777777777779', guild=SOURCE, args={'message_id': identifier}))
        self.service.process(job('register', job_id='777777777777777778', guild=SOURCE, args={'message_id': identifier}))
        self.assertFalse(self.store.get(f'WORKS|{SOURCE}', f'{CHANNEL}|{identifier}')['active'])


class ProtocolTests(unittest.TestCase):
    """DynamoDBとDiscordの通信・保存形式の契約を検証する。
    Queryのページング、添付と表示部品のJSON化、定時ジョブの生成を確認する。
    実HTTPやAWSの代わりにモックを使い、要求内容を検査する。"""
    def test_recent_success_query_pages_past_empty_and_partial_filtered_pages(self):
        table = Mock()
        pk = history_partition(DEST, SOURCE, 'MANUAL')
        first_key, second_key = {'PK': pk, 'SK': '30'}, {'PK': pk, 'SK': '20'}
        successes = [posting_item(str(i)) for i in range(10)]
        table.query.side_effect = [
            {'Items': [], 'LastEvaluatedKey': first_key},
            {'Items': successes[:3], 'LastEvaluatedKey': second_key},
            {'Items': successes[3:], 'LastEvaluatedKey': {'PK': pk, 'SK': '10'}},
        ]
        records = GatchaHistoryRepository(table=table).list_recent_successes(DEST, SOURCE, 'MANUAL')
        self.assertEqual([record.message_id for record in records], [str(i) for i in range(10)])
        self.assertTrue(all(isinstance(record, GatchaHistory) and record.status is HistoryStatus.SUCCESS for record in records))
        calls = [call.kwargs for call in table.query.call_args_list]
        self.assertEqual([call['Limit'] for call in calls], [10, 10, 7])
        self.assertEqual(calls[1]['ExclusiveStartKey'], first_key)
        self.assertEqual(calls[2]['ExclusiveStartKey'], second_key)
        self.assertTrue(all(call['ConsistentRead'] and not call['ScanIndexForward'] for call in calls))
        self.assertEqual(calls[0]['ExpressionAttributeValues'], {':pk': pk, ':status': 'SUCCESS'})
        self.assertEqual(calls[0]['ExpressionAttributeNames'], {'#status': 'status'})

    def test_recent_success_query_stops_when_fewer_than_ten_exist(self):
        table = Mock()
        pk = history_partition(DEST, SOURCE, 'MANUAL')
        table.query.side_effect = [
            {'Items': [posting_item('work')], 'LastEvaluatedKey': {'PK': pk, 'SK': '20'}},
            {'Items': []},
        ]
        records = GatchaHistoryRepository(table=table).list_recent_successes(DEST, SOURCE, 'MANUAL')
        self.assertEqual([record.message_id for record in records], ['work'])
        self.assertEqual(table.query.call_count, 2)

    def test_active_channel_work_queries_keep_prefix_across_pages(self):
        table = Mock()
        pk, prefix = f'WORKS|{SOURCE}', f'{CHANNEL}|'
        key = {'PK': pk, 'SK': prefix + '1'}
        work = {**key, 'message_id': '1', 'channel_id': CHANNEL, 'active': True}
        table.query.side_effect = [{'Items': [work], 'LastEvaluatedKey': key}, {'Items': []}]
        self.assertEqual(WorkRepository(table=table).list_by_channel(SOURCE, CHANNEL),
                         [Work(message_id='1', channel_id=CHANNEL, active=True)])
        calls = [call.kwargs for call in table.query.call_args_list]
        self.assertEqual(calls[0]['ExpressionAttributeValues'][':prefix'], prefix)
        self.assertIn('begins_with(SK, :prefix)', calls[0]['KeyConditionExpression'])
        self.assertEqual(calls[1]['ExclusiveStartKey'], key)

    def test_claim_and_status_updates_use_history_key_and_safe_metadata(self):
        table = Mock()
        repository = SlashCommandsHistoryRepository(table=table)
        request = job('timer_config', guild=SOURCE,
                      args={'guild': DEST, 'channel': CHANNEL, 'slots': [{'day': 0, 'hour': 9}]})
        table.update_item.return_value = {'Attributes': {
            'job_id': request['id'], 'timestamp': request['timestamp'], 'guild_id': SOURCE, 'channel_id': CHANNEL,
            'source_guild_id': SOURCE, 'action': request['action'], 'status': 'RUNNING', 'leaseUntil': NOW + 80,
            'target_guild_id': DEST, 'target_channel_id': CHANNEL, 'target_slots': [{'day': 0, 'hour': 9}]}}
        record = repository.claim(request, NOW)
        self.assertIsInstance(record, SlashCommandsHistory)
        self.assertIs(record.status, HistoryStatus.RUNNING)
        update = table.update_item.call_args.kwargs
        self.assertEqual(update['Key'], history_key(request))
        fields = {update['ExpressionAttributeNames'][name]: update['ExpressionAttributeValues'][value]
                  for name, value in (assignment.split(' = ') for assignment in update['UpdateExpression'][4:].split(', '))}
        self.assertEqual(fields['timestamp'], request['timestamp'])
        self.assertEqual(fields['target_guild_id'], DEST)
        self.assertEqual(fields['leaseUntil'], NOW + 80)
        self.assertNotIn('token', fields)
        self.assertNotIn('test-token', str(update))
        repository.update(request, status=HistoryStatus.EXPIRED)
        self.assertEqual(table.update_item.call_args.kwargs['Key'], update['Key'])

    def test_file_and_image_components_reference_uploaded_files(self):
        message = {'author': {'id': AUTHOR, 'username': 'alice', 'global_name': 'Alice *作品*'}, 'content': '作品 @everyone',
                   'timestamp': '2026-01-01T00:00:00Z', 'edited_timestamp': '2026-02-01T00:00:00Z'}
        files = [{'filename': 'image.png', 'gallery': True, 'spoiler': False},
                 {'filename': 'audio.mp3', 'gallery': False, 'spoiler': True}]
        result = payload(message, files, 'https://a-i-t-c.com', 'alice', source_url=ORIGINAL_URL)
        self.assertEqual(result['flags'], 32768)
        self.assertEqual(result['allowed_mentions'], {'parse': []})
        parts = result['components'][0]['components']
        self.assertIs(result['components'][0]['type'], ComponentType.CONTAINER)
        self.assertIs(parts[0]['type'], ComponentType.SECTION)
        self.assertIs(parts[0]['components'][0]['type'], ComponentType.TEXT_DISPLAY)
        self.assertEqual(parts[0]['components'][0]['content'],
                         f'# ✉️ AITC 作品ランダムガチャ 🎲\n🎲ガチャ結果\nAlice \\*作品\\*さん (<@{AUTHOR}>) からの投稿\n{ORIGINAL_URL}')
        self.assertIs(parts[0]['accessory']['type'], ComponentType.THUMBNAIL)
        self.assertIs(parts[1]['type'], ComponentType.SEPARATOR)
        self.assertTrue(parts[1]['divider'])
        self.assertIs(parts[2]['type'], ComponentType.TEXT_DISPLAY)
        self.assertEqual(parts[2]['content'], message['content'])
        self.assertIs(parts[3]['type'], ComponentType.MEDIA_GALLERY)
        self.assertIs(parts[4]['type'], ComponentType.FILE)
        self.assertIs(parts[5]['type'], ComponentType.TEXT_DISPLAY)
        self.assertEqual(parts[5]['content'], '-# 元の投稿日時：<t:1767225600:f>')
        self.assertIs(parts[6]['type'], ComponentType.SEPARATOR)
        self.assertIs(parts[-1]['type'], ComponentType.SECTION)
        self.assertIs(parts[-1]['accessory']['type'], ComponentType.BUTTON)
        self.assertEqual(parts[3]['items'][0]['media']['url'], 'attachment://image.png')
        self.assertEqual(parts[4]['file']['url'], 'attachment://audio.mp3')
        self.assertTrue(parts[4]['spoiler'])
        self.assertTrue(parts[-1]['accessory']['url'].endswith('profile?id=alice'))

    def test_original_time_follows_media_without_description_or_profile_mapping(self):
        message = {'author': {'id': AUTHOR, 'username': 'alice'}, 'content': '',
                   'timestamp': '2026-01-01T09:00:00+09:00', 'edited_timestamp': '2026-02-01T00:00:00Z'}
        for files, media_type in (([{'filename': 'image.png', 'gallery': True, 'spoiler': False}], ComponentType.MEDIA_GALLERY),
                                  ([{'filename': 'clip.mp4', 'gallery': True, 'spoiler': False}], ComponentType.MEDIA_GALLERY),
                                  ([{'filename': 'audio.mp3', 'gallery': False, 'spoiler': False}], ComponentType.FILE)):
            with self.subTest(media_type=media_type):
                parts = payload(message, files, 'https://a-i-t-c.com', None, source_url=ORIGINAL_URL)['components'][0]['components']
                self.assertIs(parts[0]['type'], ComponentType.SECTION)
                self.assertEqual(parts[1], {'type': ComponentType.SEPARATOR, 'divider': True})
                self.assertIs(parts[2]['type'], media_type)
                self.assertEqual(parts[3], {'type': ComponentType.TEXT_DISPLAY, 'content': '-# 元の投稿日時：<t:1767225600:f>'})

    def test_author_name_prefers_guild_nickname_then_global_name_then_username(self):
        for nickname, global_name, expected in (('名前*作品*', '全体表示名', '名前\\*作品\\*'),
                                                (None, '全体表示名', '全体表示名'),
                                                ('', '全体表示名', '全体表示名'),
                                                (None, None, 'alice')):
            with self.subTest(nickname=nickname, global_name=global_name):
                message = {'author': {'id': AUTHOR, 'username': 'alice', 'global_name': global_name},
                           'content': '作品', 'timestamp': '2026-01-01T00:00:00Z'}
                result = payload(message, [], 'https://a-i-t-c.com', None,
                                 source_url=ORIGINAL_URL, nickname=nickname)
                heading = result['components'][0]['components'][0]['components'][0]['content']
                self.assertEqual(heading.splitlines()[1], '🎲ガチャ結果')
                self.assertEqual(heading.splitlines()[2], f'{expected}さん (<@{AUTHOR}>) からの投稿')
                self.assertEqual(result['allowed_mentions'], {'parse': []})

    def test_guild_member_lookup_handles_missing_nickname_and_unavailable_members(self):
        client = Discord('bot-token')
        for status, body, expected in ((200, b'{"nick":"guild nickname"}', {'nick': 'guild nickname'}),
                                       (200, b'{"nick":null}', {'nick': None}),
                                       (404, b'{"code":10007}', None), (403, b'{"code":50001}', None)):
            with self.subTest(status=status, body=body), \
                 patch('discord_bot.gatcha.transport.request', return_value=(status, body)) as network:
                self.assertEqual(client.guild_member(SOURCE, AUTHOR), expected)
                self.assertEqual(network.call_args.args[1:3], ('GET', f'/api/v10/guilds/{SOURCE}/members/{AUTHOR}'))
                self.assertEqual(network.call_args.args[3]['Authorization'], 'Bot bot-token')
        for status, error_type in ((429, Retryable), (503, Retryable), (404, DiscordError)):
            with self.subTest(status=status), \
                 patch('discord_bot.gatcha.transport.request', return_value=(status, b'{"code":10004}')), \
                 self.assertRaises(error_type):
                client.guild_member(SOURCE, AUTHOR)

    def test_transport_distinguishes_uncertain_writes_and_retryable_reads(self):
        client = Discord('private-token')
        with patch('discord_bot.gatcha.transport.request', return_value=(503, b'{}')):
            with self.assertRaises(UnknownDelivery):
                client.call('POST', '/channels/x/messages', {'content': 'work'})
            with self.assertRaises(Retryable):
                client.call('GET', '/channels/x/messages/y')

    def test_downloaded_images_and_videos_share_gallery_while_audio_and_documents_use_files(self):
        originals = [('image.png', 'image/png'), ('clip.mp4', 'video/mp4'),
                     ('SPOILER_clip.webm', 'video/webm'), ('clip.mov', 'video/quicktime'),
                     ('audio.mp3', 'audio/mpeg'), ('document.pdf', 'application/pdf'),
                     ('unknown.bin', None), ('uppercase.mp4', 'Video/MP4')]
        message = {'author': {'id': AUTHOR, 'username': 'alice'}, 'content': '画像と動画',
                   'timestamp': '2026-01-01T00:00:00Z',
                   'attachments': [{'filename': filename, 'content_type': media_type, 'size': 4,
                                    'url': f'https://cdn.discordapp.com/attachments/{CHANNEL}/{AUTHOR}/{filename}'}
                                   for filename, media_type in originals]}
        with patch('discord_bot.gatcha.transport.request', return_value=(200, b'data')) as network:
            files = Discord('token').attachments(message)
        self.assertEqual(network.call_count, len(originals))
        self.assertTrue(all(file['data'] == b'data' for file in files))
        parts = payload(message, files, 'https://a-i-t-c.com', 'alice', source_url=ORIGINAL_URL)['components'][0]['components']
        gallery = next(part for part in parts if part['type'] == ComponentType.MEDIA_GALLERY)
        self.assertEqual([item['media']['url'] for item in gallery['items']], [
            'attachment://0-image.png', 'attachment://1-clip.mp4', 'attachment://2-SPOILER_clip.webm',
            'attachment://3-clip.mov', 'attachment://7-uppercase.mp4'])
        self.assertTrue(gallery['items'][2]['spoiler'])
        self.assertEqual([part['file']['url'] for part in parts if part['type'] == ComponentType.FILE], [
            'attachment://4-audio.mp3', 'attachment://5-document.pdf', 'attachment://6-unknown.bin'])

    def test_large_metadata_skips_download_and_untrusted_hosts_are_rejected(self):
        client = Discord('token')
        with patch('discord_bot.gatcha.transport.request') as network:
            with self.assertRaises(TooLarge):
                client.attachments({'attachments': [{'size': 100}]}, 10)
            with self.assertRaises(Retryable):
                client.attachments({'attachments': [{'size': 1, 'url': 'https://example.com/evil'}]})
            network.assert_not_called()

    def test_history_terminal_state_is_an_atomic_update_of_the_same_item(self):
        table = Mock()
        repository = GatchaHistoryRepository(table=table)
        repository.complete_delivery(job())
        update = table.update_item.call_args.kwargs
        self.assertEqual(update['Key'], history_key(job()))
        self.assertEqual(update['ExpressionAttributeValues'][':done'], 'SUCCESS')
        self.assertIn(':delivered', update['ConditionExpression'])
        table.put_item.assert_not_called()

    def test_scheduler_uses_jst_and_deterministic_job_ids(self):
        stamp = datetime(2026, 11, 22, 15, tzinfo=timezone.utc)
        store, queue = MemoryTable(), Mock()
        repositories = GatchaRepositories(table=store)
        store.put('TIMERS', f'GUILD#{DEST}', guild_id=DEST, channel_id=CHANNEL,
                  source_guild_id=SOURCE, slots=[{'day': 0, 'hour': 0}], version='v1')
        store.put('TIMERS', f'GUILD#{SOURCE}', guild_id=SOURCE, active=False, version='stopped')
        with patch.object(runtime, 'settings', return_value=(SOURCE, 'https://a-i-t-c.com')), \
             patch.object(runtime, 'aws', return_value=(repositories, queue, None)), \
             patch.object(scheduler.time, 'time', return_value=stamp.timestamp() + 30), \
             patch.dict(os.environ, ALLOWED_GUILD_IDS=f'{SOURCE},{DEST}', GATCHA_QUEUE_URL='queue'):
            for _ in range(2):
                self.assertEqual(scheduler.lambda_handler({'scheduled_time': stamp.isoformat()}, None)['queued'], 1)
        jobs = [json.loads(call.kwargs['MessageBody']) for call in queue.send_message.call_args_list]
        self.assertEqual(jobs[0]['id'], jobs[1]['id'])
        self.assertEqual(jobs[0]['deadline'], int(stamp.timestamp()) + 300)
        self.assertEqual(jobs[0]['source_guild_id'], SOURCE)
        self.assertEqual(jobs[0]['timestamp'], int(stamp.timestamp()) * 1000)

    def test_only_conditional_conflicts_are_treated_as_duplicate_claims(self):
        table = Mock()
        table.update_item.side_effect = ClientError({'Error': {'Code': 'ConditionalCheckFailedException'}}, 'UpdateItem')
        self.assertIsNone(GatchaHistoryRepository(table=table).claim(job(), NOW))
        table.update_item.side_effect = ClientError({'Error': {'Code': 'AccessDeniedException'}}, 'UpdateItem')
        with self.assertRaises(ClientError):
            GatchaHistoryRepository(table=table).claim(job(), NOW)

    def test_webhook_multipart_contains_real_files_without_bot_authorization(self):
        file = {'filename': 'audio.mp3', 'data': b'audio-data'}
        with patch('discord_bot.gatcha.transport.request', return_value=(200, b'{"id":"123"}')) as network:
            Discord('private-bot-token').reply(job(), {'flags': 32768, 'components': []}, [file])
        headers, body = network.call_args.args[3:5]
        self.assertNotIn('Authorization', headers)
        self.assertIn(b'audio-data', body)
        self.assertIn(b'files[0]', body)
        self.assertIn(b'"filename": "audio.mp3"', body)

    def test_component_types_are_integers_in_json_and_multipart_requests(self):
        message = {'author': {'id': AUTHOR, 'username': 'alice'}, 'content': '作品本文',
                   'timestamp': '2026-01-01T00:00:00Z'}
        attachments = [{'filename': 'image.png', 'gallery': True, 'spoiler': False, 'data': b'image-data'},
                       {'filename': 'clip.mp4', 'gallery': True, 'spoiler': False, 'data': b'video-data'},
                       {'filename': 'audio.mp3', 'gallery': False, 'spoiler': True, 'data': b'audio-data'}]
        for files in ([], attachments):
            with self.subTest(attachments=bool(files)):
                outgoing = payload(message, files, 'https://a-i-t-c.com', 'alice', source_url=ORIGINAL_URL)
                with patch('discord_bot.gatcha.transport.request', return_value=(200, b'{"id":"123"}')) as network:
                    Discord('private-bot-token').reply(job(), outgoing, files)
                headers, body = network.call_args.args[3:5]
                if files:
                    self.assertTrue(headers['Content-Type'].startswith('multipart/form-data;'))
                    encoded = body.split(b'\r\n\r\n', 1)[1].split(b'\r\n--', 1)[0]
                    self.assertIn(b'video-data', body)
                    self.assertIn(b'attachment://clip.mp4', encoded)
                else:
                    self.assertEqual(headers['Content-Type'], 'application/json')
                    encoded = body
                sent = json.loads(encoded)
                types = []
                def collect(component):
                    self.assertIs(type(component['type']), int)
                    types.append(component['type'])
                    for child in component.get('components', []):
                        collect(child)
                    if 'accessory' in component:
                        collect(component['accessory'])
                collect(sent['components'][0])
                self.assertEqual(set(types), {2, 9, 10, 11, 14, 17} | ({12, 13} if files else set()))
                self.assertEqual(sent['flags'], 32768)
                self.assertEqual(sent['allowed_mentions'], {'parse': []})
                self.assertIs(outgoing['components'][0]['type'], ComponentType.CONTAINER)

    def test_transport_does_not_serialize_unrelated_type_value_objects_as_components(self):
        with patch('discord_bot.gatcha.transport.request') as network, self.assertRaises(TypeError):
            Discord('private-token').reply(job(), {'components': [{'type': CommandOptionType.SUB_COMMAND}]})
        network.assert_not_called()


if __name__ == '__main__':
    unittest.main()
