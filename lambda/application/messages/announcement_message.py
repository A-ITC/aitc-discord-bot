"""SchedulerからSQSへ渡す月替わり・周年投稿のメッセージ契約。"""

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import ClassVar

from application.messages.scheduled_message import SCHEDULE_WINDOW_SECONDS
from domain.value_objects.announcement_type import (
    SCHEDULED_POST,
    AnnouncementSchedule,
    AnnouncementType,
)
from domain.value_objects.discord_id import DiscordId


@dataclass(frozen=True, slots=True)
class AnnouncementMessage:
    """予定時刻・投稿種別・投稿先をSQSで伝える。"""

    kind: ClassVar[str] = "announcement"
    guild_id: str
    channel_id: str
    scheduled_at: int
    post_type: AnnouncementType

    def __post_init__(self) -> None:
        """投稿先と予定時刻が投稿種別に合うことを検証する。"""
        DiscordId(self.guild_id)
        DiscordId(self.channel_id)
        if not isinstance(self.post_type, AnnouncementType):
            raise ValueError("Invalid announcement type")
        if type(self.scheduled_at) is not int or self.scheduled_at < 0:
            raise ValueError("Invalid announcement scheduled_at")
        stamp = datetime.fromtimestamp(self.scheduled_at, tz=UTC)
        if (
            AnnouncementSchedule(self.post_type.category).post_type(stamp)
            != self.post_type
        ):
            raise ValueError("Announcement type does not match the schedule")

    @classmethod
    def from_mapping(cls, value: object) -> "AnnouncementMessage":
        """受信したSQS本文の形式を検証し、投稿ジョブを復元する。"""
        if (
            not isinstance(value, dict)
            or set(value) != {"kind", "guild_id", "channel_id", "scheduled_at", "type"}
            or value["kind"] != cls.kind
        ):
            raise ValueError("Invalid announcement message")
        return cls(
            guild_id=value["guild_id"],
            channel_id=value["channel_id"],
            scheduled_at=value["scheduled_at"],
            post_type=AnnouncementType(value["type"]),
        )

    def to_json(self) -> str:
        """SQSに渡す本文を生成する。"""
        return json.dumps(
            {
                "kind": self.kind,
                "guild_id": self.guild_id,
                "channel_id": self.channel_id,
                "scheduled_at": self.scheduled_at,
                "type": self.post_type.value,
            }
        )

    def execution_job(self) -> dict[str, object]:
        """信頼できる値から実行ID・期限と共通コマンドの引数を生成する。"""
        key = f"{SCHEDULED_POST}#{self.post_type}#{self.guild_id}#{self.scheduled_at}"
        return {
            "kind": self.kind,
            "id": hashlib.sha256(key.encode()).hexdigest()[:24],
            "timestamp": self.scheduled_at * 1000,
            "guild_id": self.guild_id,
            "channel_id": self.channel_id,
            "created_at": self.scheduled_at,
            "deadline": self.scheduled_at + SCHEDULE_WINDOW_SECONDS,
            "action": {
                "command": SCHEDULED_POST,
                "sub_command": "",
            },
            "args": {
                "type": self.post_type,
            },
        }
