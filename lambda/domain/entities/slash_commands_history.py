from dataclasses import dataclass

from domain.value_objects.command_action import CommandAction
from domain.entities.job_history import JobHistory
from domain.value_objects.schedule_slot import ScheduleSlot


@dataclass(frozen=True, slots=True, kw_only=True)
class SlashCommandsHistory(JobHistory):
    """利用者が実行したコマンドの受付・処理結果を表す不変の履歴。
    操作名と、管理操作で指定された対象・投稿枠を保持する。
    作品の配信履歴とは分け、手動抽選の受付結果もこの型で扱う。"""

    action: CommandAction
    target_guild_id: str | None = None
    target_channel_id: str | None = None
    target_message_id: str | None = None
    target_slots: tuple[ScheduleSlot, ...] = ()
