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
from adapters.inbound.discord.command_mapper import to_command
from adapters.inbound.sqs.worker_input import worker_input
from domain.errors import InvalidCommand
from domain.strategies.gatcha_timer_config_strategy import GatchaTimerConfigStrategy
from domain.value_objects.command import Command, CommandContext
from domain.services.gatcha_rules import ADMIN_ROLE_ID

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
        self.assertEqual(to_command(data), Command('gatcha timer config', {'day': 'not-a-weekday', 'hour': 99}))
        self.assertEqual(data, before)

    def test_zero_false_and_empty_values_are_retained(self):
        data = {'type': 1, 'name': 'future', 'options': [
            {'type': 4, 'name': 'count', 'value': 0},
            {'type': 5, 'name': 'enabled', 'value': False},
            {'type': 3, 'name': 'text', 'value': ''}]}
        self.assertEqual(to_command(data).options, {'count': 0, 'enabled': False, 'text': ''})

    def test_duplicate_options_are_rejected_before_dictionary_conversion(self):
        option = {'type': 3, 'name': 'day', 'value': 'MON'}
        with self.assertRaises(InvalidCommand):
            to_command(self.timer([option, {**option, 'value': 'SUN'}]))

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
                to_command(data)

    def test_message_menu_maps_target_to_message_id(self):
        self.assertEqual(to_command({'type': 3, 'name': 'gatcha register', 'target_id': CHANNEL}),
                         Command('gatcha register', {'message_id': CHANNEL}))
        with self.assertRaises(InvalidCommand):
            to_command({'type': 1, 'name': 'gatcha', 'target_id': CHANNEL})

    def test_strategy_validates_missing_unknown_type_and_range_before_io(self):
        reader, timers = Mock(), Mock()
        strategy = GatchaTimerConfigStrategy(timers, reader, SOURCE, frozenset({SOURCE}))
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

    def test_legacy_timer_is_converted_to_the_same_unvalidated_options(self):
        job = {'id': 'legacy', 'guild_id': SOURCE, 'channel_id': CHANNEL, 'source_guild_id': SOURCE,
               'timestamp': 0, 'created_at': 0, 'deadline': 300, 'token': 'private-token',
               'application_id': '111111111111111111',
               'action': {'command': 'gatcha', 'sub_command': 'timer config'},
               'args': {'guild': SOURCE, 'channel': CHANNEL, 'slots': [{'day': 0, 'hour': 9}]}}
        request = worker_input(job)
        self.assertEqual(request.command, Command('gatcha timer config',
                         {'guild': SOURCE, 'channel': CHANNEL, 'day': 'MON', 'hour': 9}))
        self.assertNotIn('private-token', repr(request))

    def test_domain_command_and_context_do_not_contain_wire_or_reply_fields(self):
        self.assertEqual({field.name for field in fields(Command)}, {'name', 'options'})
        self.assertFalse({'token', 'application_id', 'node', 'data', 'legacy_job'} &
                         {field.name for field in fields(CommandContext)})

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
        for name in ('gatcha', 'work_delivery'):
            tree = ast.parse((BASE / f'ports/{name}.py').read_text(encoding='utf-8'))
            self.assertFalse(any(isinstance(node, ast.ImportFrom) and node.module and
                                 node.module.startswith(('adapters', 'application')) for node in ast.walk(tree)))


if __name__ == '__main__':
    unittest.main()
