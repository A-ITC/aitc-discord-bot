"""Master data persistence, startup wiring and operator CSV import contracts."""
import contextlib
import importlib.util
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from botocore.exceptions import ClientError, MissingDependencyException

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'lambda'))
from adapters import aws_runtime as runtime
from adapters.outbound.dynamodb.member_mapping_repository import MemberMappingRepository
from domain.value_objects.member_mapping import MemberMapping
from adapters.inbound.discord.snowflake import SnowflakeValidator
from fake_dynamodb import MemoryTable

spec = importlib.util.spec_from_file_location('manage_member_mappings', ROOT / 'scripts/manage-member-mappings.py')
manager = importlib.util.module_from_spec(spec)
spec.loader.exec_module(manager)
DISCORD_ID = '555555555555555555'


class MemberMappingTests(unittest.TestCase):
    """DiscordとWebメンバーの対応表と、その実行時の組み立てを検証する。
    保存・更新・削除・強い整合性の取得、不正データと障害の扱いを確認する。
    Web APIへの依存を持たず、Bot所有のテーブルを使うことを確かめる。"""
    def test_valid_mapping_round_trips_and_updates_only_the_same_discord_id(self):
        table = MemoryTable()
        repository = MemberMappingRepository(table=table)
        first = MemberMapping(DISCORD_ID, 'alice', SnowflakeValidator())
        repository.save(first)
        repository.save(MemberMapping('555555555555555556', 'bob', SnowflakeValidator()))
        self.assertEqual(repository.find_by_discord_id(DISCORD_ID), first)
        self.assertEqual(repository.resolve(DISCORD_ID), 'alice')
        self.assertEqual(table.get(f'DISCORD#{DISCORD_ID}', '-'), {
            'PK': f'DISCORD#{DISCORD_ID}', 'SK': '-', 'discordId': DISCORD_ID, 'memberId': 'alice'})
        repository.save(MemberMapping(DISCORD_ID, 'new-member', SnowflakeValidator()))
        self.assertEqual(repository.resolve(DISCORD_ID), 'new-member')
        self.assertEqual(repository.resolve('555555555555555556'), 'bob')
        repository.delete(DISCORD_ID)
        repository.delete(DISCORD_ID)
        self.assertIsNone(repository.resolve(DISCORD_ID))

    def test_read_uses_strong_consistency_and_does_not_call_the_web_api(self):
        table = Mock()
        table.get_item.return_value = {'Item': {'discordId': DISCORD_ID, 'memberId': 'alice'}}
        with patch('adapters.outbound.discord.transport.request', side_effect=AssertionError('Web API call')):
            self.assertEqual(MemberMappingRepository(table=table).resolve(DISCORD_ID), 'alice')
        table.get_item.assert_called_once_with(Key={'PK': f'DISCORD#{DISCORD_ID}', 'SK': '-'}, ConsistentRead=True)

    def test_invalid_ids_and_stored_data_are_not_treated_as_missing_mappings(self):
        for discord_id in (None, '', '123', 555555555555555555, True):
            with self.subTest(discord_id=discord_id), self.assertRaises(ValueError):
                MemberMapping(discord_id, 'alice', SnowflakeValidator())
        for member_id in (None, '', ' ', 'a/b', 'a?b', 'a#b', 'a\\b', '\n', 'a' * 129):
            with self.subTest(member_id=member_id), self.assertRaises(ValueError):
                MemberMapping(DISCORD_ID, member_id, SnowflakeValidator())
        table = MemoryTable()
        repository = MemberMappingRepository(table=table)
        for item in ({'discordId': DISCORD_ID, 'memberId': ''}, {'memberId': 'alice'},
                     {'discordId': '555555555555555556', 'memberId': 'alice'}):
            table.put(f'DISCORD#{DISCORD_ID}', '-', **item)
            with self.subTest(item=item), self.assertRaises(ValueError):
                repository.resolve(DISCORD_ID)

    def test_dynamodb_failure_propagates_instead_of_omitting_profile(self):
        table = Mock()
        table.get_item.side_effect = ClientError({'Error': {'Code': 'AccessDeniedException'}}, 'GetItem')
        with self.assertRaises(ClientError):
            MemberMappingRepository(table=table).resolve(DISCORD_ID)

    def test_master_repository_is_lazy_cached_and_uses_its_own_table(self):
        session, table = Mock(), MemoryTable()
        table.put(f'DISCORD#{DISCORD_ID}', '-', discordId=DISCORD_ID, memberId='alice')
        session.resource.return_value.Table.return_value = table
        with patch.object(runtime, '_member_mappings', None), \
             patch.object(runtime, 'aws', return_value=(None, None, session)), \
             patch.dict('os.environ', MASTER_TABLE_NAME='configured-master'):
            repository = runtime.member_mappings()
            self.assertEqual(repository.resolve(DISCORD_ID), 'alice')
            self.assertIs(runtime.member_mappings(), repository)
        session.resource.return_value.Table.assert_called_once_with('configured-master')

    def test_runtime_settings_no_longer_require_lookup_api_configuration(self):
        with patch.dict('os.environ', GATCHA_SOURCE_GUILD_ID=DISCORD_ID,
                        WEB_PROFILE_BASE_URL='https://a-i-t-c.com', clear=True):
            self.assertEqual(runtime.settings(), (DISCORD_ID, 'https://a-i-t-c.com'))


class MappingImportTests(unittest.TestCase):
    """運用CSVからメンバー対応表を取り込む処理を検証する。
    複数Discord ID・除外行・重複や不正値・削除と事前検証を確認する。
    AWS依存をモックし、プレビューで書き込みが起きないことも確かめる。"""
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.csv = Path(self.temporary.name) / 'members.csv'

    def write(self, content):
        self.csv.write_text(content, encoding='utf-8-sig')

    def arguments(self):
        return ['--csv', str(self.csv), '--table-name', 'master', '--profile', 'test', '--region', 'ap-northeast-1']

    def test_web_member_csv_can_supply_id_and_empty_discord_ids_are_skipped(self):
        self.write(f'id,name,discordId\nalice,Alice,{DISCORD_ID}\nbob,Bob,\n')
        self.assertEqual(manager.read_mappings(self.csv), [MemberMapping(DISCORD_ID, 'alice', SnowflakeValidator())])

    def test_csv_expands_both_discord_ids_and_supports_secondary_id_only(self):
        self.write('memberId,ignore,discordId,discordId2\n'
                   f'alice,false,{DISCORD_ID},555555555555555556\n'
                   'bob,,,555555555555555557\n'
                   'no-discord,false,,\n')
        self.assertEqual(manager.read_mappings(self.csv), [
            MemberMapping(DISCORD_ID, 'alice', SnowflakeValidator()),
            MemberMapping('555555555555555556', 'alice', SnowflakeValidator()),
            MemberMapping('555555555555555557', 'bob', SnowflakeValidator())])

    def test_ignored_rows_skip_validation_and_duplicate_detection_for_both_ids(self):
        self.write('memberId,ignore,discordId,discordId2\n'
                   ',true,bad-id,invalid\n'
                   f'ignored, TRUE ,{DISCORD_ID},555555555555555556\n'
                   f'alice,false,{DISCORD_ID},555555555555555556\n')
        self.assertEqual(manager.read_mappings(self.csv), [
            MemberMapping(DISCORD_ID, 'alice', SnowflakeValidator()), MemberMapping('555555555555555556', 'alice', SnowflakeValidator())])

    def test_invalid_or_duplicate_csv_is_fully_rejected_before_creating_aws_clients(self):
        for content in ('memberId\nalice\n', 'memberId,discordId\nalice,\n',
                        f'memberId,discordId\nalice,{DISCORD_ID}\nbob,{DISCORD_ID}\n',
                        f'memberId,discordId\nalice,{DISCORD_ID}\nbob,bad-id\n',
                        'memberId,discordId\nmissing,123,extra\n',
                        f'memberId,ignore,discordId,discordId2\nalice,false,{DISCORD_ID},bad-id\n',
                        f'memberId,ignore,discordId,discordId2\nalice,false,{DISCORD_ID},{DISCORD_ID}\n',
                        f'memberId,ignore,discordId,discordId2\nalice,false,,{DISCORD_ID}\nbob,false,{DISCORD_ID},\n',
                        f'memberId,ignore,discordId,discordId2\nalice,true,{DISCORD_ID},\n'):
            self.write(content)
            with self.subTest(content=content), patch('boto3.Session') as session, self.assertRaises(ValueError):
                manager.main(self.arguments() + ['--apply'])
            session.assert_not_called()

    def test_preview_never_creates_a_client_or_writes_and_apply_upserts_each_valid_mapping(self):
        self.write(f'memberId,ignore,discordId,discordId2\nalice,false,{DISCORD_ID},555555555555555556\n'
                   'ignored,true,555555555555555557,555555555555555558\n')
        with patch('boto3.Session') as session, contextlib.redirect_stdout(io.StringIO()):
            manager.main(self.arguments())
        session.assert_not_called()
        table = MemoryTable()
        session.return_value.resource.return_value.Table.return_value = table
        with patch('boto3.Session', session), contextlib.redirect_stdout(io.StringIO()):
            manager.main(self.arguments() + ['--apply'])
        self.assertEqual(MemberMappingRepository(table=table).resolve(DISCORD_ID), 'alice')
        self.assertEqual(MemberMappingRepository(table=table).resolve('555555555555555556'), 'alice')
        self.assertIsNone(MemberMappingRepository(table=table).resolve('555555555555555557'))
        self.assertIsNone(MemberMappingRepository(table=table).resolve('555555555555555558'))

    def test_explicit_delete_uses_the_same_repository_and_is_previewed_by_default(self):
        table = MemoryTable()
        repository = MemberMappingRepository(table=table)
        repository.save(MemberMapping(DISCORD_ID, 'alice', SnowflakeValidator()))
        arguments = ['--delete-discord-id', DISCORD_ID, '--table-name', 'master', '--profile', 'test', '--region', 'ap-northeast-1']
        with patch('boto3.Session') as session, contextlib.redirect_stdout(io.StringIO()):
            manager.main(arguments)
            session.assert_not_called()
            self.assertEqual(repository.resolve(DISCORD_ID), 'alice')
            session.return_value.resource.return_value.Table.return_value = table
            manager.main(arguments + ['--apply'])
        self.assertIsNone(repository.resolve(DISCORD_ID))

    def test_missing_login_dependency_explains_how_to_run_without_echoing_exception_details(self):
        self.write(f'memberId,ignore,discordId,discordId2\nalice,false,{DISCORD_ID},\n')
        error = io.StringIO()
        with patch('boto3.Session', side_effect=MissingDependencyException(msg='private-credential-details')), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(error):
            self.assertEqual(manager.cli(self.arguments() + ['--apply']), 1)
        self.assertIn('AWS CRT (awscrt)', error.getvalue())
        self.assertIn('uv run', error.getvalue())
        self.assertIn('boto3[crt]', error.getvalue())
        self.assertNotIn('private-credential-details', error.getvalue())


if __name__ == '__main__':
    unittest.main()
