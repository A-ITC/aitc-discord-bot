from dataclasses import dataclass

from domain.value_objects.schedule_slot import ScheduleSlot


@dataclass(frozen=True, slots=True)
class Timer:
    """投稿先ギルドに設定された自動投稿の情報を表す不変の値。
    有効状態・世代・投稿先チャンネル・登録元・投稿枠を保持する。
    停止済みの設定では投稿先と登録元を省略し、停止した世代を保持できる。"""

    guild_id: str
    active: bool
    version: str
    channel_id: str | None = None
    source_guild_id: str | None = None
    slots: tuple[ScheduleSlot, ...] = ()
    revision: str | None = None
