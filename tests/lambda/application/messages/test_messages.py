"""メッセージの互換性・不変性とJSON境界を検証する。"""

import json
import subprocess
import sys
import unittest
from dataclasses import FrozenInstanceError

from application.messages.command_message import CommandMessage
from application.messages.scheduled_message import ScheduledMessage
from domain.value_objects.command_action import CommandAction
from tests.support.dependency_rules import assert_inward_dependencies
from tests.support.paths import LAMBDA


class CommandMessageTests(unittest.TestCase):
    """通常コマンドの公開契約と安全なコピーを検証する。"""

    def setUp(self):
        """既存ドキュメントと同じ形式の本文を用意する。"""
        self.body = {
            "kind": "command",
            "id": "1581098257612800001",
            "timestamp": 1797033600000,
            "guild_id": "222222222222222222",
            "channel_id": "333333333333333333",
            "application_id": "111111111111111111",
            "token": "example-interaction-token",
            "roles": [],
            "created_at": 1797033600,
            "deadline": 1797034440,
            "data": {
                "type": 1,
                "name": "ping",
                "options": {},
            },
        }

    def test_creation_and_json_round_trip_preserve_the_existing_contract(self):
        """生成した本文が既存形式と一致し、JSONから復元できる。"""
        message = CommandMessage.create(
            id=self.body["id"],
            guild_id=self.body["guild_id"],
            channel_id=self.body["channel_id"],
            application_id=self.body["application_id"],
            token=self.body["token"],
            roles=[],
            data=self.body["data"],
            created_at=self.body["created_at"],
        )
        self.assertEqual(message.to_mapping(), self.body)
        self.assertEqual(json.loads(message.to_json()), self.body)
        self.assertEqual(CommandMessage.from_json(message.to_json().encode()), message)
        self.assertNotIn(self.body["token"], repr(message))

    def test_creation_limits_deadline_by_interaction_timestamp(self):
        """受付が遅れてもInteractionの生成時刻による期限を維持する。"""
        message = CommandMessage.create(
            id=self.body["id"],
            guild_id=self.body["guild_id"],
            channel_id=self.body["channel_id"],
            application_id=self.body["application_id"],
            token=self.body["token"],
            roles=[],
            data=self.body["data"],
            created_at=self.body["created_at"] + 900,
        )
        self.assertEqual(message.deadline, self.body["deadline"])
        self.assertEqual(CommandMessage.from_mapping(message.to_mapping()), message)

    def test_nested_inputs_and_outputs_cannot_change_the_validated_message(self):
        """入力・出力の変更と内部データの直接変更を防ぐ。"""
        self.body["data"]["options"] = {
            "text": "日本語",
            "count": 0,
            "enabled": False,
            "empty": "",
        }
        self.body["roles"].append("444444444444444444")
        message = CommandMessage.from_mapping(self.body)
        expected_json = message.to_json()
        self.body["roles"].clear()
        self.body["data"]["name"] = "changed"
        self.body["data"]["options"]["count"] = 99
        output = message.to_mapping()
        output["roles"].clear()
        output["data"]["options"]["count"] = 100
        self.assertEqual(message.to_json(), expected_json)
        self.assertEqual(CommandMessage.from_json(expected_json), message)
        with self.assertRaises(FrozenInstanceError):
            message.deadline = 0
        with self.assertRaises(TypeError):
            message.data["name"] = "changed"
        with self.assertRaises(TypeError):
            message.data["options"]["count"] = 100

    def test_message_menu_target_is_kept_in_the_wire_contract(self):
        """メニューの対象IDと空の引数辞書をそのまま保持する。"""
        self.body["data"] = {
            "type": 3,
            "name": "gatcha register",
            "options": {},
            "target_id": "444444444444444444",
        }
        self.assertEqual(
            CommandMessage.from_json(json.dumps(self.body)).to_mapping(), self.body
        )

    def test_missing_or_extra_attributes_are_rejected(self):
        """全必須属性の欠落と未定義属性を拒否する。"""
        for name in self.body:
            with self.subTest(missing=name), self.assertRaises(ValueError):
                CommandMessage.from_mapping(
                    {key: value for key, value in self.body.items() if key != name}
                )
        with self.assertRaises(ValueError):
            CommandMessage.from_mapping(
                {
                    **self.body,
                    "version": 1,
                }
            )

    def test_invalid_values_are_rejected_by_mapping_and_direct_construction(self):
        """直接生成でも型・ID・時刻・平坦な引数の検証を省略しない。"""
        changes = [
            {"guild_id": "invalid"},
            {"token": "bad/token"},
            {"timestamp": True},
            {"timestamp": 1},
            {"created_at": -1},
            {"deadline": self.body["deadline"] + 1},
            {"roles": "admin"},
            {"roles": [True]},
            {
                "data": {
                    "type": 1,
                    "name": "ping",
                },
            },
            {
                "data": {
                    "type": True,
                    "name": "ping",
                    "options": {},
                },
            },
            {
                "data": {
                    "type": 1,
                    "name": "gatcha  draw",
                    "options": {},
                },
            },
            {
                "data": {
                    "type": 1,
                    "name": "ping",
                    "options": [],
                },
            },
        ]
        for change in changes:
            value = {
                **self.body,
                **change,
            }
            with self.subTest(change=change):
                with self.assertRaises(ValueError):
                    CommandMessage.from_mapping(value)
                with self.assertRaises(ValueError):
                    CommandMessage(
                        **{key: item for key, item in value.items() if key != "kind"}
                    )
        with self.assertRaises(ValueError):
            CommandMessage.from_mapping(
                {
                    **self.body,
                    "roles": (),
                }
            )

    def test_json_rejects_nested_duplicates_and_nonfinite_numbers(self):
        """入れ子の重複キーや非有限値を解析時に拒否する。"""
        body = json.dumps(self.body)
        invalid = [body.replace('"options": {}', '"options": {"x": 1, "x": 2}')]
        invalid += [
            body.replace('"options": {}', f'"options": {{"x": {value}}}')
            for value in ("NaN", "Infinity", "-Infinity")
        ]
        for value in invalid:
            with self.subTest(body=value), self.assertRaises(ValueError):
                CommandMessage.from_json(value)


class ScheduledMessageTests(unittest.TestCase):
    """定時投稿の生成規則と既存メッセージの受信を検証する。"""

    def setUp(self):
        """既存ドキュメントと同じ形式の本文を用意する。"""
        self.body = {
            "kind": "scheduled",
            "id": "00b331c10729108b9a236b2e",
            "timestamp": 1797033600000,
            "guild_id": "222222222222222222",
            "channel_id": "333333333333333333",
            "source_guild_id": "222222222222222222",
            "created_at": 1797033600,
            "deadline": 1797033900,
            "action": {
                "command": "gatcha",
                "sub_command": "auto",
            },
            "timer_version": "1580000000000000000",
        }

    def test_creation_and_json_round_trip_preserve_the_existing_contract(self):
        """既存のID・時刻・期限・操作名で生成し、JSONから復元できる。"""
        message = ScheduledMessage.create(
            guild_id=self.body["guild_id"],
            channel_id=self.body["channel_id"],
            source_guild_id=self.body["source_guild_id"],
            scheduled_at=self.body["created_at"],
            timer_version=self.body["timer_version"],
        )
        self.assertEqual(message.to_mapping(), self.body)
        self.assertEqual(message.action, CommandAction("gatcha", "auto"))
        self.assertEqual(
            ScheduledMessage.from_json(message.to_json().encode()), message
        )
        self.assertEqual(json.loads(message.to_json()), self.body)

    def test_message_and_fixed_action_cannot_be_changed(self):
        """入力・出力の変更と固定操作の直接変更を防ぐ。"""
        message = ScheduledMessage.from_mapping(self.body)
        self.body["action"]["sub_command"] = "draw"
        output = message.to_mapping()
        output["action"]["sub_command"] = "draw"
        self.assertEqual(message.to_mapping()["action"]["sub_command"], "auto")
        with self.assertRaises(FrozenInstanceError):
            message.timer_version = "changed"
        with self.assertRaises(FrozenInstanceError):
            message.action.sub_command = "draw"

    def test_decoder_preserves_existing_id_timestamp_and_deadline_acceptance(self):
        """生成規則の再計算で受信可能な既存メッセージを狭めない。"""
        for deadline in (self.body["created_at"], self.body["created_at"] + 300):
            value = {
                **self.body,
                "id": "hourly",
                "timestamp": 0,
                "deadline": deadline,
            }
            self.assertEqual(ScheduledMessage.from_mapping(value).to_mapping(), value)

    def test_missing_or_extra_attributes_are_rejected(self):
        """全必須属性の欠落と返信用属性の混入を拒否する。"""
        for name in self.body:
            with self.subTest(missing=name), self.assertRaises(ValueError):
                ScheduledMessage.from_mapping(
                    {key: value for key, value in self.body.items() if key != name}
                )
        for name in ("token", "application_id", "roles", "data", "args", "version"):
            with self.subTest(extra=name), self.assertRaises(ValueError):
                ScheduledMessage.from_mapping(
                    {
                        **self.body,
                        name: "extra",
                    }
                )

    def test_invalid_ids_times_versions_and_actions_are_rejected(self):
        """属性の型・期限の範囲・固定操作の不正を拒否する。"""
        changes = [
            {"id": ""},
            {"guild_id": 222222222222222222},
            {"channel_id": "invalid"},
            {"source_guild_id": None},
            {"timer_version": ""},
            {"timer_version": 1},
            {"timestamp": True},
            {"created_at": -1},
            {"deadline": self.body["created_at"] - 1},
            {"deadline": self.body["deadline"] + 1},
            {
                "action": {
                    "command": "gatcha",
                    "sub_command": "draw",
                },
            },
        ]
        for change in changes:
            value = {
                **self.body,
                **change,
            }
            with self.subTest(change=change), self.assertRaises(ValueError):
                ScheduledMessage.from_mapping(value)

    def test_direct_construction_also_checks_time_constraints(self):
        """直接生成と生成ファクトリーでも不正な時刻を拒否する。"""
        values = {
            key: value
            for key, value in self.body.items()
            if key not in ("kind", "action")
        }
        with self.assertRaises(ValueError):
            ScheduledMessage(
                **{
                    **values,
                    "deadline": True,
                }
            )
        for stamp in (True, -1, 1.0, "1797033600"):
            with self.subTest(stamp=stamp), self.assertRaises(ValueError):
                ScheduledMessage.create(
                    guild_id=self.body["guild_id"],
                    channel_id=self.body["channel_id"],
                    source_guild_id=self.body["source_guild_id"],
                    scheduled_at=stamp,
                    timer_version="v1",
                )

    def test_json_rejects_duplicate_fields_and_nonfinite_numbers(self):
        """JSON解析で重複属性と非有限値を拒否する。"""
        body = json.dumps(self.body)
        invalid = [
            body.replace(
                '"kind": "scheduled"', '"kind": "scheduled", "kind": "scheduled"'
            )
        ]
        invalid += [
            body.replace('"timestamp": 1797033600000', f'"timestamp": {value}')
            for value in ("NaN", "Infinity", "-Infinity")
        ]
        for value in invalid:
            with self.subTest(body=value), self.assertRaises(ValueError):
                ScheduledMessage.from_json(value)


class MessageDependencyTests(unittest.TestCase):
    """メッセージが通信アダプターから独立していることを検証する。"""

    def test_imports_without_adapters_aws_or_environment_configuration(self):
        """メッセージの利用だけでは外部依存を読み込まない。"""
        code = (
            "import sys; sys.path.insert(0, sys.argv[1]); "
            "from application.messages.command_message import CommandMessage; "
            "from application.messages.scheduled_message import ScheduledMessage; "
            "assert not any(name.split('.')[0] in "
            "{'boto3', 'botocore', 'adapters', 'composition', 'cryptography'} for name in sys.modules)"
        )
        subprocess.run(
            [sys.executable, "-c", code, str(LAMBDA)],
            check=True,
            capture_output=True,
            text=True,
        )

    def test_imports_only_inward_dependencies(self):
        """メッセージとValueObjectの依存方向を保つ。"""
        for path in (
            "application/messages/command_message.py",
            "application/messages/scheduled_message.py",
            "application/messages/json_body.py",
        ):
            assert_inward_dependencies(
                self, path, {"adapters", "boto3", "botocore", "composition"}
            )
        for path in (
            "domain/value_objects/discord_id.py",
            "domain/value_objects/application_command_type.py",
            "domain/value_objects/integer_type.py",
        ):
            assert_inward_dependencies(
                self,
                path,
                {"application", "adapters", "boto3", "botocore", "composition"},
            )
