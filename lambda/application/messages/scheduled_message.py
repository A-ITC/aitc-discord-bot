"""定時投稿メッセージの生成・検証・本文変換を集約する。"""

import hashlib
import json
from dataclasses import dataclass, fields
from typing import ClassVar

from application.messages.json_body import load_body
from domain.value_objects.command_action import CommandAction
from domain.value_objects.discord_id import DiscordId

SCHEDULE_WINDOW_SECONDS = 300


@dataclass(frozen=True, slots=True)
class ScheduledMessage:
    """SQSで送受信する定時投稿メッセージの不変の値。"""

    kind: ClassVar[str] = "scheduled"
    action: ClassVar[CommandAction] = CommandAction("gatcha", "auto")
    WINDOW_SECONDS: ClassVar[int] = SCHEDULE_WINDOW_SECONDS

    id: str
    guild_id: str
    channel_id: str
    source_guild_id: str
    timestamp: int
    created_at: int
    deadline: int
    timer_version: str

    def __post_init__(self):
        """属性の型・ID・時刻と実行期限の範囲を検証する。"""
        # 外部形式と直接生成の両方に同じ制約を適用する。
        for name in ("id", "timer_version"):
            if not isinstance(getattr(self, name), str) or not getattr(self, name):
                raise ValueError(f"Invalid scheduled {name}")
        for name in ("guild_id", "channel_id", "source_guild_id"):
            DiscordId(getattr(self, name))
        for name in ("timestamp", "created_at", "deadline"):
            value = getattr(self, name)
            if type(value) is not int or value < 0:
                raise ValueError(f"Invalid scheduled {name}")
        if (
            not self.created_at
            <= self.deadline
            <= self.created_at + self.WINDOW_SECONDS
        ):
            raise ValueError("Invalid scheduled deadline")

    @classmethod
    def create(
        cls,
        *,
        guild_id: str,
        channel_id: str,
        source_guild_id: str,
        scheduled_at: int,
        timer_version: str,
    ) -> "ScheduledMessage":
        """投稿先と予定時刻からID・時刻・期限を生成する。"""
        if type(scheduled_at) is not int or scheduled_at < 0:
            raise ValueError("Invalid scheduled created_at")
        job_id = hashlib.sha256(f"{guild_id}#{scheduled_at}".encode()).hexdigest()[:24]
        return cls(
            id=job_id,
            guild_id=guild_id,
            channel_id=channel_id,
            source_guild_id=source_guild_id,
            timestamp=scheduled_at * 1000,
            created_at=scheduled_at,
            deadline=scheduled_at + cls.WINDOW_SECONDS,
            timer_version=timer_version,
        )

    @classmethod
    def from_mapping(cls, value: object) -> "ScheduledMessage":
        """必須属性と固定操作を検証して辞書から復元する。"""
        if not isinstance(value, dict) or value.get("kind") != cls.kind:
            raise ValueError("Unsupported scheduled message")
        names = {attribute.name for attribute in fields(cls)}
        if set(value) != names | {"kind", "action"}:
            raise ValueError("Unexpected scheduled message fields")
        if value["action"] != {
            "command": cls.action.command,
            "sub_command": cls.action.sub_command,
        }:
            raise ValueError("Invalid scheduled action")
        return cls(**{name: value[name] for name in names})

    @classmethod
    def from_json(cls, body: str | bytes) -> "ScheduledMessage":
        """JSON本文を厳密に解析してメッセージを復元する。"""
        return cls.from_mapping(load_body(body))

    def to_mapping(self) -> dict[str, object]:
        """実行処理や送信本文へ渡す独立した辞書を返す。"""
        return {
            "kind": self.kind,
            "action": {
                "command": self.action.command,
                "sub_command": self.action.sub_command,
            },
            **{
                attribute.name: getattr(self, attribute.name)
                for attribute in fields(self)
            },
        }

    def to_json(self) -> str:
        """SQSのMessageBodyに渡すJSON文字列へ変換する。"""
        return json.dumps(self.to_mapping(), allow_nan=False)
