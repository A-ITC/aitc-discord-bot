"""履歴の保存と実行状態の管理に使う識別情報を定義する。"""

from dataclasses import dataclass
from typing import Literal

from .command_action import CommandAction
from .schedule_slot import ScheduleSlot
from .announcement_type import AnnouncementType


@dataclass(frozen=True, slots=True)
class HistoryIdentity:
    """ジョブの識別情報と操作対象を表す不変の値。

    操作名と登録元から履歴の保存先を選び、時刻とジョブIDで履歴を識別する。"""

    job_id: str
    timestamp_ms: int
    guild_id: str
    channel_id: str
    action: CommandAction
    source_guild_id: str | None = None
    # 管理操作の対象は、コマンドを実行したギルドやチャンネルと区別して記録する。
    target_guild_id: str | None = None
    target_channel_id: str | None = None
    target_message_id: str | None = None
    target_slots: tuple[ScheduleSlot, ...] = ()
    announcement_type: AnnouncementType | None = None
    announcement_scheduled: bool = False

    @property
    def is_posting(self) -> bool:
        """登録元が確定した手動抽選または自動投稿のジョブかを判定する。"""
        # 手動抽選の受付時は登録元が未確定のため、コマンド履歴を使う。
        return (
            self.source_guild_id is not None
            and self.action.command == "gatcha"
            and self.action.sub_command in ("draw", "auto")
        )

    @property
    def mode(self) -> Literal["MANUAL", "AUTO"]:
        """配信履歴の区分として、自動投稿はAUTO、手動抽選はMANUALを返す。"""
        return (
            "AUTO"
            if self.action.sub_command == "auto" or self.announcement_scheduled
            else "MANUAL"
        )
