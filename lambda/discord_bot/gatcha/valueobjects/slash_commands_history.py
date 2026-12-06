from dataclasses import dataclass

from .command_action import CommandAction
from .job_history import JobHistory
from .schedule_slot import ScheduleSlot


@dataclass(frozen=True, slots=True, kw_only=True)
class SlashCommandsHistory(JobHistory):
    action: CommandAction
    target_guild_id: str | None = None
    target_channel_id: str | None = None
    target_message_id: str | None = None
    target_slots: tuple[ScheduleSlot, ...] = ()
