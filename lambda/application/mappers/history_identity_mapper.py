"""履歴へ保存可能な経路・識別情報だけを抽出する。"""

from __future__ import annotations
from typing import TYPE_CHECKING

from domain.value_objects.command_action import CommandAction
from domain.value_objects.announcement_type import SCHEDULED_POST, AnnouncementType
from domain.value_objects.history_identity import HistoryIdentity
from domain.value_objects.schedule_slot import ScheduleSlot

if TYPE_CHECKING:
    from application.dto.command_request import CommandMessageBody
    from application.dto.command_execution_dto import ExecutionJob, ScheduledMessageBody


def execution_job(message: CommandMessageBody, action: CommandAction):
    """境界で変換済みの操作情報を使用する。外部コマンドの階層は解釈しない。"""
    return {
        **{
            key: value for key, value in message.items() if key not in ("data", "roles")
        },
        "action": {
            "command": action.command,
            "sub_command": action.sub_command,
        },
        "args": {},
    }


def history_identity(
    job: HistoryIdentity | ExecutionJob | ScheduledMessageBody,
) -> HistoryIdentity:
    """実行データから履歴用の識別情報を生成する。"""
    if isinstance(job, HistoryIdentity):
        return job
    action, args = job["action"], job.get("args", {})
    if (
        not isinstance(action, dict)
        or set(action)
        != {
            "command",
            "sub_command",
        }
        or not isinstance(action["command"], str)
        or not action["command"]
        or not isinstance(action["sub_command"], str)
    ):
        raise ValueError("Expected a command/sub_command action map")
    return HistoryIdentity(
        job_id=job["id"],
        timestamp_ms=job["timestamp"],
        guild_id=job["guild_id"],
        channel_id=job["channel_id"],
        action=CommandAction(**action),
        source_guild_id=job.get("source_guild_id"),
        target_guild_id=args.get("guild"),
        target_channel_id=args.get("channel"),
        target_message_id=args.get("message_id"),
        target_slots=tuple(ScheduleSlot(**slot) for slot in args.get("slots", [])),
        announcement_type=AnnouncementType(args["type"])
        if action["command"] == SCHEDULED_POST and "type" in args
        else None,
        announcement_scheduled=job.get("kind") == "announcement",
    )
