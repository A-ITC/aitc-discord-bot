"""Tokenを含まない、保存・実行状態管理用の識別情報。"""
from dataclasses import dataclass
from typing import Literal

from .command_action import CommandAction
from .schedule_slot import ScheduleSlot


@dataclass(frozen=True, slots=True)
class HistoryIdentity:
    job_id: str
    timestamp_ms: int
    guild_id: str
    channel_id: str
    action: CommandAction
    source_guild_id: str | None = None
    target_guild_id: str | None = None
    target_channel_id: str | None = None
    target_message_id: str | None = None
    target_slots: tuple[ScheduleSlot, ...] = ()

    @property
    def is_posting(self) -> bool:
        return (self.source_guild_id is not None and self.action.command == "gatcha"
                and self.action.sub_command in ("draw", "auto"))

    @property
    def mode(self) -> Literal["MANUAL", "AUTO"]:
        return "AUTO" if self.action.sub_command == "auto" else "MANUAL"
