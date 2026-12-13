"""Flat command conversion, strategy-owned validation, and dependency boundaries."""
import ast
import copy
from dataclasses import fields
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

BASE = Path(__file__).resolve().parents[1] / 'lambda'
sys.path.insert(0, str(BASE))
from adapters.inbound.discord.command_mapper import to_command, flatten_command_data, flat_command_data
from adapters.inbound.sqs.worker_input import worker_input
from domain.errors import InvalidCommand
from domain.strategies.gatcha_timer_config_strategy import GatchaTimerConfigStrategy
from domain.strategies.gatcha_register_strategy import GatchaRegisterStrategy
from domain.value_objects.command import Command, CommandContext
from domain.services.gatcha_rules import ADMIN_ROLE_ID
from adapters.inbound.discord.snowflake import SnowflakeValidator

SOURCE = '222222222222222222'
CHANNEL = '333333333333333333'


class FlatCommandTests(unittest.TestCase):
    def timer(self, options):
        return {'type': 1, 'name': 'gatcha', 'options': [
            {'type': 2, 'name': 'timer', 'options': [
                {'type': 1, 'name': 'config', 'options': options}]}]}

    def test_conversion_preserves_values_without_mutating_input(self):
        data = self.timer([{'type': 3, 'name': 'day', 'value': 'not-a-weekday'},
                           {'type': 4, 'name': 'hour', 'value': 99}])
        before = copy.deepcopy(data)
        self.assertEqual(to_command(flatten_command_data(data)), Command('gatcha timer config', {'day': 'not-a-weekday', 'hour': 99}))
        self.assertEqual(data, before)

    def test_zero_false_and_empty_values_are_retained(self):
        data = {'type': 1, 'name': 'future', 'options': [
            {'type': 4, 'name': 'count', 'value': 0},
            {'type': 5, 'name': 'enabled', 'value': False},
            {'type': 3, 'name': 'text', 'value': ''}]}
        self.assertEqual(to_command(flatten_command_data(data)).options, {'count': 0, 'enabled': False, 'text': ''})

    def test_all_leaf_option_types_are_validated_then_removed_without_changing_values(self):
        cases = [(3, ''), (4, 0), (5, False), (6, SOURCE), (7, CHANNEL), (8, SOURCE),
                 (9, SOURCE), (10, 0), (10, 1.25), (11, CHANNEL)]
        for option_type, value in cases:
            raw = {'type': 1, 'name': 'future', 'options': [{'type': option_type, 'name': 'argument', 'value': value}]}
            before = copy.deepcopy(raw)
            with self.subTest(option_type=option_type, value=value):
                flattened = flatten_command_data(raw)
                self.assertEqual(flattened, {'type': 1, 'name': 'future', 'options': {'argument': value}})
                self.assertIs(type(flattened['options']['argument']), type(value))
                self.assertEqual(flat_command_data(flattened), flattened)
                self.assertEqual(raw, before)

    def test_combined_name_can_exceed_discord_single_segment_limit(self):
        names = ('a' * 32, 'b' * 32, 'c' * 32)
        raw = {'type': 1, 'name': names[0], 'options': [{'type': 2, 'name': names[1],
               'options': [{'type': 1, 'name': names[2]}]}]}
        flattened = flatten_command_data(raw)
        self.assertEqual(len(flattened['name']), 98)
        self.assertEqual(to_command(flattened), Command(' '.join(names), {}))

    def test_empty_options_are_always_emitted_for_slash_and_menu_commands(self):
        cases = [
            {'type': 1, 'name': 'ping'},
            {'type': 1, 'name': 'ping', 'options': []},
            {'type': 1, 'name': 'gatcha', 'options': [{'type': 1, 'name': 'draw'}]},
            {'type': 3, 'name': 'gatcha register', 'target_id': CHANNEL},
            {'type': 2, 'name': 'future', 'target_id': SOURCE},
        ]
        for raw in cases:
            with self.subTest(raw=raw):
                flattened = flatten_command_data(raw)
                self.assertEqual(flattened['options'], {})
                self.assertEqual(flat_command_data(flattened), flattened)
                if 'target_id' in raw:
                    self.assertEqual(flattened['target_id'], raw['target_id'])

    def test_flat_wire_contract_requires_options_for_every_command_type(self):
        for kind in (1, 2, 3):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                flat_command_data({'type': kind, 'name': 'ping'})

    def test_flat_wire_contract_rejects_arrays_invalid_names_and_non_scalar_values(self):
        options = [
            None, [], 'guild', 1, False,
            [{'name': 'guild', 'value': SOURCE}],
            [{'name': 'guild', 'type': 3, 'value': SOURCE}],
            [{'name': 'timer', 'options': [{'name': 'remove'}]}],
            [{'name': 'guild', 'value': SOURCE}, {'name': 'guild', 'value': CHANNEL}],
            {'guild': {'type': 3, 'value': SOURCE}},
            {'timer': {'options': [{'name': 'remove'}]}},
            {'guild': None}, {'guild': {}}, {'guild': []},
            {'number': float('nan')}, {'number': float('inf')}, {'number': float('-inf')},
            {'': SOURCE}, {'bad name': SOURCE}, {'a' * 33: SOURCE}, {1: SOURCE},
            {f'argument{index}': index for index in range(26)},
        ]
        for arguments in options:
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                flat_command_data({'type': 1, 'name': 'gatcha timer remove', 'options': arguments})

    def test_option_dictionary_accepts_up_to_25_arguments(self):
        arguments = {f'argument{index}': index for index in range(25)}
        raw = {'type': 1, 'name': 'future', 'options': [
            {'type': 4, 'name': name, 'value': value} for name, value in arguments.items()]}
        flattened = flatten_command_data(raw)
        self.assertEqual(flattened['options'], arguments)
        self.assertEqual(to_command(flattened).options, arguments)

    def test_application_command_type_still_distinguishes_slash_and_message_menu(self):
        from adapters.inbound.discord.command_mapper import map_command
        slash = map_command({'type': 1, 'name': 'gatcha remove',
                             'options': {'message_id': CHANNEL}})
        menu = map_command({'type': 3, 'name': 'gatcha remove', 'target_id': CHANNEL, 'options': {}})
        self.assertEqual(slash.command, menu.command)
        self.assertFalse(slash.message_menu)
        self.assertTrue(menu.message_menu)

    def test_duplicate_options_are_rejected_before_dictionary_conversion(self):
        option = {'type': 3, 'name': 'day', 'value': 'MON'}
        with self.assertRaises(InvalidCommand):
            flatten_command_data(self.timer([option, {**option, 'value': 'SUN'}]))

    def test_ambiguous_and_extra_hierarchies_are_rejected(self):
        malformed = [
            {'type': 1, 'name': 'gatcha timer config'},
            {'type': 1, 'name': 'gatcha', 'options': [
                {'type': 1, 'name': 'draw'}, {'type': 1, 'name': 'remove'}]},
            self.timer([{'type': 1, 'name': 'extra'}]),
            {'type': 1, 'name': 'gatcha', 'options': [
                {'type': 2, 'name': 'timer', 'options': [{'type': 2, 'name': 'config'}]}]},
        ]
        for data in malformed:
            with self.subTest(data=data), self.assertRaises(InvalidCommand):
                flatten_command_data(data)

    def test_message_menu_maps_target_to_message_id(self):
        self.assertEqual(to_command({'type': 3, 'name': 'gatcha register', 'target_id': CHANNEL, 'options': {}}),
                         Command('gatcha register', {'message_id': CHANNEL}))
        with self.assertRaises(InvalidCommand):
            to_command({'type': 1, 'name': 'gatcha', 'target_id': CHANNEL, 'options': {}})

    def test_strategy_validates_missing_unknown_type_and_range_before_io(self):
        reader, timers = Mock(), Mock()
        strategy = GatchaTimerConfigStrategy(timers, reader, SOURCE, frozenset({SOURCE}), SnowflakeValidator())
        context = CommandContext('job', SOURCE, CHANNEL, 0, 0, 300, (ADMIN_ROLE_ID,))
        valid = {'guild': SOURCE, 'channel': CHANNEL, 'day': 'MON', 'hour': 0}
        invalid = [dict(valid, hour=True), dict(valid, hour='9'), dict(valid, hour=24),
                   dict(valid, day='secret-day'), dict(valid, guild=123), dict(valid, extra='secret'),
                   {key: value for key, value in valid.items() if key != 'channel'}]
        for options in invalid:
            with self.subTest(options=options), self.assertRaises(InvalidCommand):
                strategy.validate(options, context)
        self.assertEqual(strategy.validate(valid, context).values['slots'], [{'day': 0, 'hour': 0}])
        self.assertEqual(reader.mock_calls, [])
        self.assertEqual(timers.mock_calls, [])

    def test_messages_without_kind_are_rejected(self):
        job = {'id': 'legacy', 'guild_id': SOURCE, 'channel_id': CHANNEL, 'source_guild_id': SOURCE,
               'timestamp': 0, 'created_at': 0, 'deadline': 300, 'token': 'private-token',
               'application_id': '111111111111111111',
               'action': {'command': 'gatcha', 'sub_command': 'timer config'},
               'args': {'guild': SOURCE, 'channel': CHANNEL, 'slots': [{'day': 0, 'hour': 9}]}}
        for operation in ('draw', 'channel add', 'timer config', 'auto'):
            with self.subTest(operation=operation), self.assertRaises(ValueError):
                worker_input({**job, 'action': {'command': 'gatcha', 'sub_command': operation}})

    def test_domain_command_and_context_do_not_contain_wire_or_reply_fields(self):
        self.assertEqual({field.name for field in fields(Command)}, {'name', 'options'})
        self.assertFalse({'token', 'application_id', 'node', 'data', 'legacy_job', 'trusted_legacy'} &
                         {field.name for field in fields(CommandContext)})

    def test_management_requires_roles_and_message_menu_without_a_trusted_bypass(self):
        reader, sources, works = Mock(), Mock(), Mock()
        strategy = GatchaRegisterStrategy(sources, works, reader, SOURCE, SnowflakeValidator())
        options = {'message_id': CHANNEL}
        for roles, menu in [((), True), ((ADMIN_ROLE_ID,), False)]:
            context = CommandContext('job', SOURCE, CHANNEL, 0, 0, 300, roles, menu)
            with self.subTest(roles=roles, menu=menu), self.assertRaises(InvalidCommand):
                strategy.validate(options, context)
        context = CommandContext('job', SOURCE, CHANNEL, 0, 0, 300, (ADMIN_ROLE_ID,), True)
        self.assertEqual(strategy.validate(options, context).values, options)
        self.assertEqual(reader.mock_calls + sources.mock_calls + works.mock_calls, [])

    def test_scheduled_messages_require_the_current_envelope_and_no_reply_fields(self):
        scheduled = {'kind': 'scheduled', 'id': 'hourly',
                     'guild_id': SOURCE, 'channel_id': CHANNEL, 'source_guild_id': SOURCE,
                     'timestamp': 0, 'created_at': 0, 'deadline': 300, 'timer_version': 'v1',
                     'action': {'command': 'gatcha', 'sub_command': 'auto'}}
        self.assertEqual(worker_input(scheduled).job, scheduled)
        invalid = [{key: value for key, value in scheduled.items() if key != name}
                   for name in ('kind', 'timer_version')]
        invalid += [{**scheduled, **change} for change in (
            {'version': True}, {'version': 2}, {'kind': 'other'}, {'deadline': True},
            {'deadline': 301}, {'created_at': -1}, {'token': 'private'},
            {'application_id': '111111111111111111'}, {'args': {}},
            {'action': {'command': 'gatcha', 'sub_command': 'draw'}})]
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(ValueError):
                worker_input(value)

    def test_domain_and_application_import_only_inward_dependencies(self):
        for layer, forbidden in [('domain', {'adapters', 'application', 'composition', 'boto3', 'botocore'}),
                                 ('application', {'adapters', 'composition', 'boto3', 'botocore'})]:
            for path in (BASE / layer).rglob('*.py'):
                for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                    names = ([node.module] if isinstance(node, ast.ImportFrom) and node.module else
                             [alias.name for alias in node.names] if isinstance(node, ast.Import) else [])
                    with self.subTest(path=path):
                        self.assertFalse({name.split('.')[0] for name in names} & forbidden)
        # Ports used directly by domain strategies must not depend on application.
        for name in ('gatcha', 'work_delivery', 'identifier_validator', 'execution', 'delivery'):
            tree = ast.parse((BASE / f'ports/{name}.py').read_text(encoding='utf-8'))
            self.assertFalse(any(isinstance(node, ast.ImportFrom) and node.module and
                                 node.module.startswith(('adapters', 'application')) for node in ast.walk(tree)))


if __name__ == '__main__':
    unittest.main()
