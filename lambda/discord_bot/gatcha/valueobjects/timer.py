from dataclasses import dataclass

from .schedule_slot import ScheduleSlot


@dataclass(frozen=True, slots=True)
class Timer:
    guild_id: str
    active: bool
    version: str
    channel_id: str | None = None
    source_guild_id: str | None = None
    slots: tuple[ScheduleSlot, ...] = ()
    revision: str | None = None
