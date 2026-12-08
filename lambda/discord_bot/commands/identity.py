"""Token-free execution and persistence identity."""
from dataclasses import dataclass
from typing import Literal
from ..gatcha.valueobjects.command_action import CommandAction
from ..gatcha.valueobjects.schedule_slot import ScheduleSlot


@dataclass(frozen=True, slots=True)
class HistoryIdentity:
    """履歴の識別と保存に必要な情報だけを保持する不変の値。
    ジョブID・生成時刻・操作・対象情報をキューのデータから取り出す。
    返信TokenとApplication IDを含めず、実行処理と保存処理を分離する。"""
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

    @classmethod
    def from_job(cls, job):
        if isinstance(job, cls):
            return job
        if job.get("kind") == "command" and "action" not in job:
            from .messages import execution_job
            job = execution_job(job)
        action = job["action"]
        if (not isinstance(action, dict) or set(action) != {"command", "sub_command"}
                or not isinstance(action["command"], str) or not action["command"]
                or not isinstance(action["sub_command"], str)):
            raise ValueError("Expected a command/sub_command action map")
        args = job.get("args", {})
        return cls(job_id=job["id"], timestamp_ms=int(job["timestamp"]), guild_id=job["guild_id"],
                   channel_id=job["channel_id"], action=CommandAction(**action),
                   source_guild_id=job.get("source_guild_id"), target_guild_id=args.get("guild"),
                   target_channel_id=args.get("channel"), target_message_id=args.get("message_id"),
                   target_slots=tuple(ScheduleSlot(**slot) for slot in args.get("slots", [])))
