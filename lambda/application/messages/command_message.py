"""通常コマンドメッセージの生成・検証・本文変換を集約する。"""

import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from types import MappingProxyType
from typing import ClassVar

from application.messages.json_body import load_body
from domain.errors import InvalidCommand
from domain.value_objects.application_command_type import ApplicationCommandType as Type
from domain.value_objects.discord_id import DiscordId


@dataclass(frozen=True, slots=True)
class CommandMessage:
    """HTTP受付とSQS受信で共有する通常コマンドの不変の値。"""

    kind: ClassVar[str] = "command"
    WINDOW_SECONDS: ClassVar[int] = 840

    id: str
    timestamp: int
    guild_id: str
    channel_id: str
    application_id: str
    token: str = field(repr=False)
    roles: tuple[str, ...]
    created_at: int
    deadline: int
    data: Mapping[str, object] = field(repr=False)

    def __post_init__(self):
        """属性・返信情報・平坦なコマンドを検証して不変にする。"""
        for name in ("id", "guild_id", "channel_id", "application_id"):
            DiscordId(getattr(self, name))
        self.validate_token(self.token)
        for name in ("timestamp", "created_at", "deadline"):
            value = getattr(self, name)
            if type(value) is not int or value < 0:
                raise ValueError("Invalid command time")
        if self.timestamp != DiscordId(self.id).timestamp_ms:
            raise ValueError("Invalid interaction timestamp")
        if self.deadline > min(
            self.created_at + self.WINDOW_SECONDS,
            self.timestamp // 1000 + self.WINDOW_SECONDS,
        ):
            raise ValueError("Invalid command deadline")
        if not isinstance(self.roles, (list, tuple)):
            raise ValueError("Invalid command roles")
        for role in self.roles:
            DiscordId(role)
        # 呼び出し元の辞書・リストと、内部の検証済みデータを分離する。
        data = self.validate_data(self.data)
        data["options"] = MappingProxyType(data["options"])
        object.__setattr__(self, "data", MappingProxyType(data))
        object.__setattr__(self, "roles", tuple(self.roles))

    @classmethod
    def create(
        cls,
        *,
        id: str,
        guild_id: str,
        channel_id: str,
        application_id: str,
        token: str,
        roles: list[str],
        data: dict,
        created_at: int,
    ) -> "CommandMessage":
        """抽出済みの受付情報に生成時刻と実行期限を付ける。"""
        if type(created_at) is not int or created_at < 0:
            raise ValueError("Invalid command time")
        timestamp = DiscordId(id).timestamp_ms
        return cls(
            id=id,
            timestamp=timestamp,
            guild_id=guild_id,
            channel_id=channel_id,
            application_id=application_id,
            token=token,
            roles=roles,
            data=data,
            created_at=created_at,
            deadline=min(
                created_at + cls.WINDOW_SECONDS, timestamp // 1000 + cls.WINDOW_SECONDS
            ),
        )

    @classmethod
    def from_mapping(cls, value: object) -> "CommandMessage":
        """定義済み属性だけを受け付けて辞書から復元する。"""
        if not isinstance(value, dict) or value.get("kind") != cls.kind:
            raise ValueError("Unsupported command envelope")
        names = {attribute.name for attribute in fields(cls)}
        if set(value) != names | {"kind"}:
            raise ValueError("Unexpected command envelope fields")
        if not isinstance(value["roles"], list):
            raise ValueError("Invalid command roles")
        return cls(**{name: value[name] for name in names})

    @classmethod
    def from_json(cls, body: str | bytes) -> "CommandMessage":
        """JSON本文を厳密に解析してメッセージを復元する。"""
        return cls.from_mapping(load_body(body))

    def to_mapping(self) -> dict[str, object]:
        """実行処理や送信本文へ渡す独立した辞書を返す。"""
        return {
            "kind": self.kind,
            **{
                attribute.name: getattr(self, attribute.name)
                for attribute in fields(self)
            },
            "roles": list(self.roles),
            "data": {
                **self.data,
                "options": dict(self.data["options"]),
            },
        }

    def to_json(self) -> str:
        """SQSのMessageBodyに渡すJSON文字列へ変換する。"""
        return json.dumps(self.to_mapping(), allow_nan=False)

    @staticmethod
    def validate_token(value: object) -> str:
        """返信用Tokenの文字列形式を検証する。"""
        if not isinstance(value, str) or not re.fullmatch(
            r"[A-Za-z0-9._-]{1,256}", value
        ):
            raise InvalidCommand("Interaction Tokenが不正です。")
        return value

    @staticmethod
    def validate_segment(name: object) -> str:
        """階層名や引数名が空白を含まない1〜32文字かを検証する。"""
        if (
            not isinstance(name, str)
            or not 1 <= len(name) <= 32
            or any(character.isspace() for character in name)
        ):
            raise InvalidCommand("コマンドの階層が不正です。")
        return name

    @staticmethod
    def validate_option_value(value: object):
        """引数値が有限のJSONスカラーであることを検証する。"""
        if type(value) not in (str, int, float, bool) or (
            type(value) is float and not math.isfinite(value)
        ):
            raise InvalidCommand("引数の型が不正です。")
        return value

    @classmethod
    def validate_data(cls, value: object) -> dict:
        """平坦なコマンド名・引数・対象IDを検証してコピーする。"""
        if not isinstance(value, dict) or not {
            "type",
            "name",
            "options",
        } <= set(value):
            raise ValueError("Invalid command data")
        if (
            set(value)
            - {
                "type",
                "name",
                "options",
                "target_id",
            }
            or type(value["type"]) is not int
        ):
            raise ValueError("Unexpected command data")
        # 種別に応じた名前と、平坦な引数辞書を検証する。
        kind, name = Type(value["type"]), value["name"]
        if kind == Type.CHAT_INPUT:
            if not isinstance(name, str) or not 1 <= len(name.split(" ")) <= 3:
                raise ValueError("Invalid command name")
            for segment in name.split(" "):
                cls.validate_segment(segment)
        elif not isinstance(name, str) or not 1 <= len(name) <= 32:
            raise ValueError("Invalid command name")
        options = value["options"]
        if not isinstance(options, dict) or len(options) > 25:
            raise ValueError("Invalid command options")
        for name, argument in options.items():
            cls.validate_segment(name)
            cls.validate_option_value(argument)
        if "target_id" in value and not isinstance(value["target_id"], str):
            raise ValueError("Invalid target ID")
        return {
            **value,
            "options": dict(options),
        }
