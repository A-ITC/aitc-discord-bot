"""Behavior and DynamoDB contracts for the per-item repositories."""
from dataclasses import FrozenInstanceError
from decimal import Decimal
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

from botocore.exceptions import ClientError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lambda'))
from discord_bot.gatcha.errors import Retryable
from discord_bot.gatcha.valueobjects.history_status import HistoryStatus
from discord_bot.gatcha.repositories import GatchaRepositories
from discord_bot.gatcha.valueobjects.timer import Timer
from discord_bot.gatcha.valueobjects.source_channel import SourceChannel
from discord_bot.gatcha.valueobjects.work import Work
from discord_bot.gatcha.valueobjects.gatcha_history import GatchaHistory
from discord_bot.gatcha.valueobjects.slash_commands_history import SlashCommandsHistory
from discord_bot.gatcha.valueobjects.schedule_slot import ScheduleSlot
from discord_bot.gatcha.valueobjects.command_action import CommandAction
from discord_bot.gatcha import runtime
from fake_dynamodb import MemoryTable


def job(action='draw', **values):
    return {'id': 'job', 'action': {'command': 'gatcha', 'sub_command': action.replace('_', ' ')}, 'timestamp': 1000000,
            'guild_id': 'destination', 'channel_id': 'destination-channel',
            'source_guild_id': 'source', 'args': {}, 'token': 'never-store-this-token', **values}


class RepositoryTests(unittest.TestCase):
    def setUp(self):
        self.table = MemoryTable()
        self.repositories = GatchaRepositories(table=self.table)

    def test_sources_are_scoped_to_guilds_and_reject_older_management_operations(self):
        sources = self.repositories.sources
        self.assertTrue(sources.save('source', 'channel', active=True, revision='100'))
        self.assertTrue(sources.save('source', 'channel', active=False, revision='102'))
        self.assertFalse(sources.save('source', 'channel', active=True, revision='101'))
        sources.save('other-source', 'channel', active=True, revision='100')
        self.assertEqual(sources.list_active('source'), [])
        self.assertEqual(sources.list_active('other-source')[0].channel_id, 'channel')
        self.assertFalse(sources.find_by_id('source', 'channel').active)
        self.assertIsNone(sources.find_by_id('source', 'missing'))
        self.assertFalse(hasattr(sources.find_by_id('other-source', 'channel'), 'PK'))
        self.assertFalse(hasattr(sources.find_by_id('other-source', 'channel'), 'SK'))

    def test_work_reads_and_disabling_are_scoped_to_the_full_work_identity(self):
        works = self.repositories.works
        for guild, channel in (('source', 'channel'), ('source', 'other-channel'), ('other-source', 'channel')):
            works.save(guild, channel, 'message', active=True, revision='100')
        works.disable('source', 'channel', 'message')
        work = works.find_by_id('source', 'channel', 'message')
        self.assertFalse(work.active)
        self.assertEqual(work.revision, '100'.zfill(20))
        self.assertEqual(works.list_by_channel('source', 'channel'), [work])
        self.assertTrue(works.find_by_id('source', 'other-channel', 'message').active)
        self.assertTrue(works.find_by_id('other-source', 'channel', 'message').active)
        works.disable('source', 'channel', 'missing')
        self.assertIsNone(works.find_by_id('source', 'channel', 'missing'))

    def test_work_tombstones_prevent_a_queued_registration_from_reactivating_work(self):
        works = self.repositories.works
        self.assertTrue(works.save('source', 'channel', 'message', active=False, revision='102'))
        self.assertFalse(works.save('source', 'channel', 'message', active=True, revision='101'))
        self.assertFalse(works.find_by_id('source', 'channel', 'message').active)
        self.assertTrue(works.save('source', 'channel', 'message', active=True, revision='103'))
        self.assertTrue(works.find_by_id('source', 'channel', 'message').active)

    def test_timer_stop_removes_configuration_and_keeps_a_generation_tombstone(self):
        timers = self.repositories.timers
        values = dict(channel_id='channel', source_guild_id='source', slots=[{'day': 0, 'hour': 9}])
        self.assertTrue(timers.save('destination', revision='100', **values))
        self.assertEqual(timers.list_active()[0].source_guild_id, 'source')
        self.assertTrue(timers.stop('destination', revision='102'))
        self.assertFalse(timers.save('destination', revision='101', **values))
        self.assertEqual(timers.find_by_guild('destination'), Timer(
            guild_id='destination', active=False, version='102', revision='102'.zfill(20)))
        self.assertEqual(timers.list_active(), [])

    def test_get_query_and_claim_return_immutable_value_objects_including_nested_values(self):
        self.repositories.sources.save('source', 'channel', active=True, revision='100')
        self.repositories.works.save('source', 'channel', 'message', active=True, revision='100')
        raw_slots = [{'day': 0, 'hour': 9}]
        self.repositories.timers.save('destination', channel_id='channel', source_guild_id='source',
                                      slots=raw_slots, revision='100')
        management = job('timer config', args={'guild': 'destination', 'slots': raw_slots})
        self.repositories.slash_commands_history.receive(management)
        posting = self.repositories.gatcha_history.claim(job(), 100)
        command = self.repositories.slash_commands_history.claim(management, 100)
        timer = self.repositories.timers.find_by_guild('destination')
        values = ((self.repositories.sources.find_by_id('source', 'channel'), SourceChannel),
                  (self.repositories.sources.list_active('source')[0], SourceChannel),
                  (self.repositories.works.find_by_id('source', 'channel', 'message'), Work),
                  (self.repositories.works.list_by_channel('source', 'channel')[0], Work),
                  (timer, Timer), (self.repositories.timers.list_active()[0], Timer),
                  (posting, GatchaHistory), (command, SlashCommandsHistory))
        for value, expected_type in values:
            with self.subTest(type=expected_type):
                self.assertIsInstance(value, expected_type)
                self.assertNotIsInstance(value, dict)
                field = 'status' if isinstance(value, (GatchaHistory, SlashCommandsHistory)) else 'active'
                with self.assertRaises(FrozenInstanceError):
                    setattr(value, field, None)
        self.assertEqual(timer.slots, (ScheduleSlot(day=0, hour=9),))
        self.assertEqual(command.target_slots, timer.slots)
        self.assertEqual(command.action, CommandAction('gatcha', 'timer config'))
        with self.assertRaises(FrozenInstanceError):
            timer.slots[0].hour = 10
        with self.assertRaises(FrozenInstanceError):
            command.action.command = 'ping'
        raw_slots[0]['hour'] = 11
        self.table.items['TIMERS', 'GUILD#destination']['slots'][0]['hour'] = 12
        self.assertEqual(timer.slots[0].hour, 9)
        self.assertEqual(command.target_slots[0].hour, 9)

    def test_dynamodb_decimal_attributes_become_python_integers(self):
        self.table.put('TIMERS', 'GUILD#destination', guild_id='destination', version='100', active=True,
                       channel_id='channel', source_guild_id='source',
                       slots=[{'day': Decimal('0'), 'hour': Decimal('9')}])
        slot = self.repositories.timers.find_by_guild('destination').slots[0]
        self.assertIs(type(slot.day), int)
        self.assertIs(type(slot.hour), int)
        history, request = self.repositories.gatcha_history, job()
        history.claim(request, 100)
        saved = self.table.get_job(request)
        self.table.items[saved['PK'], saved['SK']].update(timestamp=Decimal('1000000'), leaseUntil=Decimal('180'),
                                                       posted_timestamp_ms=Decimal('1000100'))
        record = history.find_by_job(request)
        self.assertEqual((record.timestamp, record.lease_until, record.posted_timestamp_ms), (1000000, 180, 1000100))
        for number in (record.timestamp, record.lease_until, record.posted_timestamp_ms):
            self.assertIs(type(number), int)

    def test_malformed_items_raise_instead_of_returning_untyped_or_partial_data(self):
        cases = (
            (self.repositories.sources, 'SOURCES|source', 'channel',
             {'channel_id': 'channel', 'active': 'true'}, lambda repo: repo.list_active('source')),
            (self.repositories.works, 'WORKS|source', 'channel|message',
             {'channel_id': 'channel', 'active': True}, lambda repo: repo.find_by_id('source', 'channel', 'message')),
            (self.repositories.timers, 'TIMERS', 'GUILD#destination',
             {'guild_id': 'destination', 'version': '100', 'channel_id': 'channel', 'source_guild_id': 'source',
              'slots': [{'day': 7, 'hour': 9}]}, lambda repo: repo.list_active()),
        )
        for repository, pk, sk, attributes, read in cases:
            with self.subTest(repository=type(repository).__name__):
                self.table.put(pk, sk, **attributes)
                with self.assertRaises(ValueError):
                    read(repository)
        for request in (job(), job('register')):
            history = self.repositories.history_for(request)
            history.claim(request, 100)
            saved = self.table.get_job(request)
            self.table.items[saved['PK'], saved['SK']]['timestamp'] = Decimal('1.5')
            with self.subTest(history=type(history).__name__), self.assertRaises(ValueError):
                history.find_by_job(request)

    def test_missing_items_and_conflicting_claims_return_none(self):
        self.assertIsNone(self.repositories.sources.find_by_id('source', 'missing'))
        self.assertIsNone(self.repositories.works.find_by_id('source', 'channel', 'missing'))
        self.assertIsNone(self.repositories.timers.find_by_guild('missing'))
        for request in (job(), job('register')):
            history = self.repositories.history_for(request)
            self.assertIsNone(history.find_by_job(request))
            self.assertIsNotNone(history.claim(request, 100))
            self.assertIsNone(history.claim(request, 100))

    def test_posting_and_management_histories_have_independent_execution_states(self):
        posting, management = job(), job('register', args={'message_id': 'message', 'token': 'untrusted'})
        self.assertIs(self.repositories.history_for(posting), self.repositories.gatcha_history)
        self.assertIs(self.repositories.history_for(management), self.repositories.slash_commands_history)
        self.repositories.gatcha_history.claim(posting, 100)
        self.repositories.slash_commands_history.claim(management, 100)
        self.repositories.slash_commands_history.update(management, status=HistoryStatus.SUCCESS)
        self.assertEqual(self.repositories.gatcha_history.find_by_job(posting).status, HistoryStatus.RUNNING)
        saved = self.repositories.slash_commands_history.find_by_job(management)
        self.assertEqual(saved.target_message_id, 'message')
        self.assertEqual(saved.status, HistoryStatus.SUCCESS)
        self.assertNotIn('token', str(self.table.items))
        with self.assertRaises(ValueError):
            self.repositories.gatcha_history.claim(management, 100)
        with self.assertRaises(ValueError):
            self.repositories.slash_commands_history.claim(job('auto'), 100)

    def test_history_leases_retry_and_atomic_success_use_the_same_record(self):
        history, request = self.repositories.gatcha_history, job()
        self.assertEqual(history.claim(request, 100).status, HistoryStatus.RUNNING)
        self.assertIsNone(history.claim(request, 180))
        self.assertEqual(history.claim(request, 181).lease_until, 261)
        history.update(request, status=HistoryStatus.RETRY, result='temporary_failure')
        self.assertEqual(history.claim(request, 182).result, 'temporary_failure')
        with self.assertRaises(ClientError):
            history.complete_delivery(request)
        history.update(request, status=HistoryStatus.DELIVERED, posted_message_id='posted', message_id='message')
        history.complete_delivery(request)
        history.complete_delivery(request)
        self.assertIsNone(history.claim(request, 300))
        saved = history.find_by_job(request)
        self.assertEqual(saved.status, HistoryStatus.SUCCESS)
        self.assertEqual(saved.posted_message_id, 'posted')
        self.assertEqual(saved.timestamp, request['timestamp'])
        self.assertEqual(len(self.table.items), 1)

    def test_history_status_round_trips_as_a_string_in_dynamodb_and_a_value_object_in_repositories(self):
        for request in (job(), job('register')):
            history = self.repositories.history_for(request)
            for status in HistoryStatus:
                with self.subTest(action=request['action'], status=status):
                    history.update(request, status=status)
                    self.assertIs(history.find_by_job(request).status, status)
                    self.assertEqual(self.table.get_job(request)['status'], status.value)
                    self.assertIs(type(self.table.get_job(request)['status']), str)
        request = job()
        history = self.repositories.gatcha_history
        history.update(request, status=HistoryStatus.SUCCESS, message_id='message')
        self.assertIs(history.list_recent_successes('destination', 'source', 'MANUAL')[0].status,
                      HistoryStatus.SUCCESS)

    def test_history_updates_require_a_status_value_object_before_writing(self):
        for request in (job(), job('register')):
            for value in ('SUCCESS', 'INVALID', None, 1, {}, []):
                with self.subTest(action=request['action'], status=value), self.assertRaises(TypeError):
                    self.repositories.history_for(request).update(request, status=value)
        self.assertEqual(self.table.items, {})

    def test_gatcha_history_does_not_store_action_or_skipped_for_manual_and_automatic_jobs(self):
        history = self.repositories.gatcha_history
        for request in (job(), job('auto')):
            with self.subTest(action=request['action']):
                history.claim(request, 100)
                history.update(request, status=HistoryStatus.DELIVERED, message_id='message')
                history.complete_delivery(request)
                saved = self.table.get_job(request)
                self.assertNotIn('action', saved)
                self.assertNotIn('skipped', saved)
                for name, value in (('action', request['action']), ('skipped', ['message'])):
                    with self.assertRaises(ValueError):
                        history.update(request, **{name: value})

    def test_unknown_persisted_status_is_rejected_when_loading_history(self):
        for request in (job(), job('register')):
            history = self.repositories.history_for(request)
            history.claim(request, 100)
            saved = self.table.get_job(request)
            self.table.items[saved['PK'], saved['SK']]['status'] = 'INVALID'
            with self.subTest(action=request['action']), self.assertRaises(ValueError):
                history.find_by_job(request)

    def test_history_updates_reject_tokens_and_changes_to_job_identity(self):
        for history, request in ((self.repositories.gatcha_history, job()),
                                 (self.repositories.slash_commands_history, job('register'))):
            for name, value in (('token', 'private'), ('timestamp', 123), ('job_id', 'other')):
                with self.subTest(repository=type(history).__name__, attribute=name), self.assertRaises(ValueError):
                    history.update(request, **{name: value})
        self.assertEqual(self.table.items, {})

    def test_slash_command_receipt_and_late_updates_do_not_regress_completed_or_delivered_commands(self):
        history = self.repositories.slash_commands_history
        request = job('register')
        history.receive(request)
        self.assertIs(history.find_by_job(request).status, HistoryStatus.QUEUED)
        history.claim(request, 100)
        history.update_pending(request, status=HistoryStatus.DELIVERED)
        history.update_pending(request, status=HistoryStatus.RETRY)
        self.assertIs(history.find_by_job(request).status, HistoryStatus.DELIVERED)
        history.update_pending(request, status=HistoryStatus.SUCCESS)
        history.receive(request)
        history.update_pending(request, status=HistoryStatus.RETRY)
        self.assertIs(history.find_by_job(request).status, HistoryStatus.SUCCESS)
        self.assertEqual(len(self.table.items), 1)

    def test_history_actions_must_have_the_command_and_subcommand_string_fields(self):
        for action in ('draw', {}, {'command': 'gatcha'}, {'command': 'gatcha', 'sub_command': None},
                       {'command': 'gatcha', 'sub_command': 'draw', 'token': 'private'}):
            with self.subTest(action=action), self.assertRaises(ValueError):
                self.repositories.slash_commands_history.update({**job(), 'action': action}, status=HistoryStatus.SUCCESS)

    def test_locks_are_scoped_and_only_the_owner_can_release_them(self):
        locks = self.repositories.delivery_locks
        locks.acquire('destination', 'source', 'MANUAL', 'owner', 100)
        with self.assertRaises(Retryable):
            locks.acquire('destination', 'source', 'MANUAL', 'other', 180)
        locks.release('destination', 'source', 'MANUAL', 'other')
        with self.assertRaises(Retryable):
            locks.acquire('destination', 'source', 'MANUAL', 'other', 100)
        locks.acquire('destination', 'other-source', 'MANUAL', 'other', 100)
        locks.acquire('destination', 'source', 'AUTO', 'other', 100)
        locks.acquire('destination', 'source', 'MANUAL', 'new-owner', 181)
        locks.release('destination', 'source', 'MANUAL', 'owner')
        locks.release('destination', 'source', 'MANUAL', 'new-owner')
        locks.acquire('destination', 'source', 'MANUAL', 'owner', 182)

    def test_cooldown_is_per_destination_and_allows_the_same_job_to_retry(self):
        cooldowns = self.repositories.cooldowns
        self.assertTrue(cooldowns.try_acquire('destination', 'job', 100))
        self.assertFalse(cooldowns.try_acquire('destination', 'other', 129))
        self.assertTrue(cooldowns.try_acquire('other-destination', 'other', 100))
        self.assertTrue(cooldowns.try_acquire('destination', 'job', 129))
        self.assertFalse(cooldowns.try_acquire('destination', 'other', 130))
        self.assertTrue(cooldowns.try_acquire('destination', 'other', 159))

    def test_unexpected_dynamodb_failures_are_never_treated_as_conditional_conflicts(self):
        cases = (
            ('sources', 'save', ('source', 'channel'), {'active': True, 'revision': '100'}, 'put_item'),
            ('works', 'disable', ('source', 'channel', 'message'), {}, 'update_item'),
            ('timers', 'stop', ('destination',), {'revision': '100'}, 'put_item'),
            ('gatcha_history', 'claim', (job(), 100), {}, 'update_item'),
            ('slash_commands_history', 'claim', (job('register'), 100), {}, 'update_item'),
            ('slash_commands_history', 'receive', (job('register'),), {}, 'put_item'),
            ('slash_commands_history', 'update_pending', (job('register'),), {'status': HistoryStatus.SUCCESS}, 'update_item'),
            ('delivery_locks', 'acquire', ('destination', 'source', 'MANUAL', 'job', 100), {}, 'put_item'),
            ('delivery_locks', 'release', ('destination', 'source', 'MANUAL', 'job'), {}, 'delete_item'),
            ('cooldowns', 'try_acquire', ('destination', 'job', 100), {}, 'update_item'),
        )
        for name, method, args, kwargs, operation in cases:
            with self.subTest(repository=name, method=method):
                table = Mock()
                getattr(table, operation).side_effect = ClientError({'Error': {'Code': 'AccessDeniedException'}}, operation)
                repository = getattr(GatchaRepositories(table=table), name)
                with self.assertRaises(ClientError):
                    getattr(repository, method)(*args, **kwargs)

    def test_runtime_builds_and_caches_repositories_for_the_configured_table(self):
        self.table.put('SOURCES|source', 'channel', channel_id='channel', active=True)
        session = Mock()
        session.resource.return_value.Table.return_value = self.table
        with patch.object(runtime, '_aws_clients', None), patch('boto3.Session', return_value=session) as create_session, \
             patch.dict('os.environ', GATCHA_TABLE_NAME='configured-table'):
            repositories, queue, saved_session = runtime.aws()
            self.assertEqual(repositories.sources.find_by_id('source', 'channel').channel_id, 'channel')
            self.assertIs(runtime.aws()[0], repositories)
            self.assertIs(saved_session, session)
            self.assertIs(queue, session.client.return_value)
            session.resource.return_value.Table.assert_called_once_with('configured-table')
            create_session.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
