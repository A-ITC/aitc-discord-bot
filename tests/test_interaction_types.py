"""Protocol value objects and their conversion at the JSON boundary."""
import copy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lambda'))
from adapters.inbound.discord.history import command_action
from adapters.inbound.discord.interaction_types import interaction_types
from adapters.inbound.discord.interactions import parse_interaction
from adapters.inbound.http.responses import RequestError
from adapters.shared.discord.application_command_type import ApplicationCommandType
from adapters.shared.discord.command_option_type import CommandOptionType
from adapters.shared.discord.component_type import ComponentType
from adapters.shared.discord.interaction_type import InteractionType


class DiscordTypeTests(unittest.TestCase):
    """Discordの数値種別を表すEnumの契約を検証する。
    定義値の対応と、不正な型・未定義値の拒否を確認する。
    同じ数値でも、異なる種別や生の整数と等しく扱われないことを保証する。"""
    def test_named_values_match_the_discord_protocol(self):
        definitions = (
            (InteractionType, ('PING', 'APPLICATION_COMMAND', 'MESSAGE_COMPONENT',
                               'APPLICATION_COMMAND_AUTOCOMPLETE', 'MODAL_SUBMIT')),
            (ApplicationCommandType, ('CHAT_INPUT', 'USER', 'MESSAGE', 'PRIMARY_ENTRY_POINT')),
            (CommandOptionType, ('SUB_COMMAND', 'SUB_COMMAND_GROUP', 'STRING', 'INTEGER', 'BOOLEAN',
                                 'USER', 'CHANNEL', 'ROLE', 'MENTIONABLE', 'NUMBER', 'ATTACHMENT')),
        )
        for value_type, names in definitions:
            for value, name in enumerate(names, 1):
                with self.subTest(value_type=value_type.__name__, name=name):
                    self.assertIs(value_type(value), getattr(value_type, name))
                    self.assertEqual(value_type(value).value, value)
                    self.assertIs(value_type(value_type(value)), value_type(value))

    def test_numeric_types_reject_bools_floats_strings_and_unknown_values(self):
        for value_type in (InteractionType, ApplicationCommandType, CommandOptionType, ComponentType):
            for value in (True, False, 1.0, '1', '', None, [], {}, -1, 0, 99):
                with self.subTest(value_type=value_type.__name__, value=value), self.assertRaises(ValueError):
                    value_type(value)

    def test_equal_numbers_from_different_type_categories_do_not_compare_equal(self):
        values = (InteractionType.PING, ApplicationCommandType.CHAT_INPUT, CommandOptionType.SUB_COMMAND,
                  ComponentType.ACTION_ROW)
        self.assertEqual(len(set(values)), 4)
        for value in values:
            self.assertNotEqual(value, 1)
            self.assertEqual(len({value, type(value)(1)}), 1)
            with self.assertRaises(AttributeError):
                value.value = 99
            for other in values:
                if type(other) is not type(value):
                    with self.assertRaises(ValueError):
                        type(value)(other)

    def test_component_types_match_discord_values_and_reject_unassigned_numbers(self):
        names = ('ACTION_ROW', 'BUTTON', 'STRING_SELECT', 'TEXT_INPUT', 'USER_SELECT', 'ROLE_SELECT',
                 'MENTIONABLE_SELECT', 'CHANNEL_SELECT', 'SECTION', 'TEXT_DISPLAY', 'THUMBNAIL',
                 'MEDIA_GALLERY', 'FILE', 'SEPARATOR', 'CONTAINER', 'LABEL', 'FILE_UPLOAD',
                 'RADIO_GROUP', 'CHECKBOX_GROUP', 'CHECKBOX')
        values = (*range(1, 15), 17, 18, 19, 21, 22, 23)
        for name, value in zip(names, values, strict=True):
            with self.subTest(name=name):
                self.assertIs(ComponentType(value), getattr(ComponentType, name))
        for value in (15, 16, 20):
            with self.subTest(value=value), self.assertRaises(ValueError):
                ComponentType(value)


class InteractionTypeParsingTests(unittest.TestCase):
    """Interaction内の種別変換と、入れ子の引数解析を検証する。
    変換の再適用、不正な型や構造の拒否、元データの保持を確認する。
    コマンド以外のInteractionでは、無関係なデータを変換しないことも確かめる。"""
    def nested_command(self):
        return {'type': 2, 'data': {'type': 1, 'name': 'future', 'options': [
            {'type': 2, 'name': 'group', 'options': [
                {'type': 1, 'name': 'run', 'options': [
                    {'type': 3, 'name': 'text', 'value': 'value'},
                    {'type': 4, 'name': 'count', 'value': 4}]}]}],
            'resolved': {'messages': {'message': {'type': 0}}}}}

    def test_parser_converts_all_three_levels_and_nested_options(self):
        parsed = parse_interaction(json.dumps(self.nested_command()).encode())
        self.assertIs(parsed['type'], InteractionType.APPLICATION_COMMAND)
        self.assertIs(parsed['data']['type'], ApplicationCommandType.CHAT_INPUT)
        group = parsed['data']['options'][0]
        self.assertIs(group['type'], CommandOptionType.SUB_COMMAND_GROUP)
        subcommand = group['options'][0]
        self.assertIs(subcommand['type'], CommandOptionType.SUB_COMMAND)
        self.assertIs(subcommand['options'][0]['type'], CommandOptionType.STRING)
        self.assertIs(subcommand['options'][1]['type'], CommandOptionType.INTEGER)
        self.assertIs(type(subcommand['options'][1]['value']), int)
        self.assertEqual(parsed['data']['resolved']['messages']['message']['type'], 0)
        self.assertEqual(command_action(parsed['data']), {'command': 'future', 'sub_command': 'group run'})
        self.assertEqual(command_action(self.nested_command()['data']), command_action(parsed['data']))

    def test_conversion_is_idempotent_and_keeps_original_wire_data_unchanged(self):
        raw = self.nested_command()
        before = copy.deepcopy(raw)
        parsed = interaction_types(raw)
        self.assertEqual(interaction_types(parsed), parsed)
        self.assertEqual(raw, before)
        self.assertEqual(json.loads(json.dumps(raw)), before)
        self.assertIs(type(raw['data']['options'][0]['type']), int)

    def test_each_invalid_type_is_rejected_at_its_own_protocol_level(self):
        for value in (True, 1.0, '1', None, 0, 99):
            for level, reason in (('interaction', 'invalid_interaction'), ('command', 'invalid_command'),
                                   ('option', 'invalid_options')):
                request = self.nested_command()
                target = request if level == 'interaction' else request['data'] if level == 'command' else (
                    request['data']['options'][0]['options'][0]['options'][0])
                target['type'] = value
                with self.subTest(level=level, value=value), self.assertRaises(RequestError) as caught:
                    parse_interaction(json.dumps(request).encode())
                self.assertEqual(caught.exception.status, 400)
                self.assertEqual(caught.exception.reason, reason)

    def test_missing_and_malformed_nested_options_are_rejected(self):
        for value in (None, {}, ['not-an-option'], [{}]):
            request = self.nested_command()
            request['data']['options'][0]['options'] = value
            with self.subTest(value=value), self.assertRaises(RequestError) as caught:
                parse_interaction(json.dumps(request).encode())
            self.assertEqual(caught.exception.reason, 'invalid_options')

    def test_protocol_ping_and_components_do_not_convert_unrelated_data_types(self):
        self.assertEqual(parse_interaction(b'{"type":1}'), {'type': InteractionType.PING})
        component = parse_interaction(b'{"type":3,"data":{"component_type":2,"type":99}}')
        self.assertIs(component['type'], InteractionType.MESSAGE_COMPONENT)
        self.assertEqual(component['data'], {'component_type': 2, 'type': 99})


if __name__ == '__main__':
    unittest.main()
