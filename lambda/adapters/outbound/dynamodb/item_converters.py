"""Convert DynamoDB attributes to typed, immutable repository results."""
from collections.abc import Mapping
from decimal import Decimal
from typing import Literal, TypedDict, overload

from domain.value_objects.command_action import CommandAction
from domain.entities.gatcha_history import GatchaHistory
from domain.value_objects.history_status import HistoryStatus
from domain.value_objects.schedule_slot import ScheduleSlot
from domain.entities.slash_commands_history import SlashCommandsHistory
from domain.entities.source_channel import SourceChannel
from domain.entities.timer import Timer
from domain.entities.work import Work


@overload
def string(item: Mapping[str, object], name: str, *, optional: Literal[False] = False) -> str: ...


@overload
def string(item: Mapping[str, object], name: str, *, optional: bool) -> str | None: ...


def string(item: Mapping[str, object], name: str, *, optional: bool = False) -> str | None:
    value = item.get(name)
    if optional and name not in item:
        return None
    if not isinstance(value, str) or not value:
        raise ValueError(f"Invalid stored {name}: expected a nonempty string")
    return value


@overload
def integer(item: Mapping[str, object], name: str, *, optional: Literal[False] = False) -> int: ...


@overload
def integer(item: Mapping[str, object], name: str, *, optional: bool) -> int | None: ...


def integer(item: Mapping[str, object], name: str, *, optional: bool = False) -> int | None:
    if optional and name not in item:
        return None
    value = item.get(name)
    if type(value) is int:
        return value
    if isinstance(value, Decimal) and value.is_finite() and value == value.to_integral_value():
        return int(value)
    raise ValueError(f"Invalid stored {name}: expected an integer")


def active(item: Mapping[str, object], *, default: bool = False) -> bool:
    """保存された有効状態を検証して取得する。"""
    value = item.get("active", default)
    if type(value) is not bool:
        raise ValueError("Invalid stored active: expected a boolean")
    return value


def slots(value: object) -> tuple[ScheduleSlot, ...]:
    if not isinstance(value, list):
        raise ValueError("Invalid stored slots: expected a list")
    result = []
    for item in value:
        if not isinstance(item, Mapping):
            raise ValueError("Invalid stored slot: expected a map")
        result.append(ScheduleSlot(day=integer(item, "day"), hour=integer(item, "hour")))
    return tuple(result)


def source_channel(item: Mapping[str, object]) -> SourceChannel:
    return SourceChannel(channel_id=string(item, "channel_id"), active=active(item),
                         revision=string(item, "revision", optional=True))


def work(item: Mapping[str, object]) -> Work:
    return Work(channel_id=string(item, "channel_id"), message_id=string(item, "message_id"),
                active=active(item), revision=string(item, "revision", optional=True))


def timer(item: Mapping[str, object]) -> Timer:
    enabled = active(item, default=True)
    result = Timer(guild_id=string(item, "guild_id"), active=enabled, version=string(item, "version"),
                   channel_id=string(item, "channel_id", optional=not enabled),
                   source_guild_id=string(item, "source_guild_id", optional=not enabled),
                   slots=slots(item.get("slots", [])), revision=string(item, "revision", optional=True))
    if enabled and not result.slots:
        raise ValueError("Active timer must have a schedule slot")
    return result


class HistoryFields(TypedDict):
    """各種履歴の変換処理で共有する属性の型。
    ジョブ識別情報・実行状態・リース・通知結果を宣言する。
    DynamoDBの属性を検証した後、履歴の値オブジェクト生成へ渡す。"""
    job_id: str
    timestamp: int
    guild_id: str
    channel_id: str
    status: HistoryStatus
    source_guild_id: str | None
    lease_until: int | None
    result: str | None
    notification_text: str | None
    completion_status: HistoryStatus | None


def history_fields(item: Mapping[str, object]) -> HistoryFields:
    return dict(
        job_id=string(item, "job_id"),
        timestamp=integer(item, "timestamp"),
        guild_id=string(item, "guild_id"),
        channel_id=string(item, "channel_id"),
        status=HistoryStatus(item.get("status")),
        source_guild_id=string(item, "source_guild_id", optional=True),
        lease_until=integer(item, "leaseUntil", optional=True),
        result=string(item, "result", optional=True),
        notification_text=string(item, "notification_text", optional=True),
        completion_status=HistoryStatus(item["completion_status"]) if "completion_status" in item else None,
    )


def gatcha_history(item: Mapping[str, object]) -> GatchaHistory:
    mode = item.get("mode")
    if mode not in ("MANUAL", "AUTO"):
        raise ValueError("Invalid stored mode")
    fields = history_fields(item)
    if fields["source_guild_id"] is None:
        raise ValueError("Posting history must have a source guild")
    return GatchaHistory(**fields, mode=mode,
                         source_channel_id=string(item, "source_channel_id", optional=True),
                         message_id=string(item, "message_id", optional=True),
                         source_url=string(item, "source_url", optional=True),
                         posted_message_id=string(item, "posted_message_id", optional=True),
                         posted_timestamp_ms=integer(item, "posted_timestamp_ms", optional=True),
                         posted_at=string(item, "posted_at", optional=True),
                         details_payload_json=string(item, "details_payload_json", optional=True),
                         details_message_id=string(item, "details_message_id", optional=True))


def slash_commands_history(item: Mapping[str, object]) -> SlashCommandsHistory:
    action = item.get("action")
    if (not isinstance(action, Mapping) or set(action) != {
        "command",
        "sub_command",
    }
            or not isinstance(action["sub_command"], str)):
        raise ValueError("Invalid stored action")
    return SlashCommandsHistory(**history_fields(item),
                                action=CommandAction(command=string(action, "command"), sub_command=action["sub_command"]),
                                target_guild_id=string(item, "target_guild_id", optional=True),
                                target_channel_id=string(item, "target_channel_id", optional=True),
                                target_message_id=string(item, "target_message_id", optional=True),
                                target_slots=slots(item.get("target_slots", [])))
