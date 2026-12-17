"""Validate the Scheduler message selected by kind."""
from application.dto.command_execution_dto import ScheduledMessage
from adapters.inbound.discord.snowflake import snowflake


def decode_scheduled_message(value: object) -> ScheduledMessage:
    """自動投稿メッセージの属性・ID・時刻・操作名と設定世代を検証する。"""
    if not isinstance(value, dict) or value.get("kind") != "scheduled":
        raise ValueError("Unsupported scheduled message")
    fields = {
        "kind",
        "id",
        "timestamp",
        "guild_id",
        "channel_id",
        "source_guild_id",
        "created_at",
        "deadline",
        "action",
        "timer_version",
    }
    if set(value) != fields:
        raise ValueError("Unexpected scheduled message fields")
    for name in ("id", "timer_version"):
        if not isinstance(value[name], str) or not value[name]:
            raise ValueError(f"Invalid scheduled {name}")
    for name in ("guild_id", "channel_id", "source_guild_id"):
        snowflake(value[name])
    for name in ("timestamp", "created_at", "deadline"):
        if type(value[name]) is not int or value[name] < 0:
            raise ValueError(f"Invalid scheduled {name}")
    if not value["created_at"] <= value["deadline"] <= value["created_at"] + 300:
        raise ValueError("Invalid scheduled deadline")
    if value["action"] != {
        "command": "gatcha",
        "sub_command": "auto",
    }:
        raise ValueError("Invalid scheduled action")
    return dict(value)
