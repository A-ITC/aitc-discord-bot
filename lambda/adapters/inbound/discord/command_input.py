"""Minimal flat command envelopes. No business interpretation at intake."""
import time
from application.dto.handle_command_dto import CommandData, CommandMessage

from adapters.inbound.discord.command_mapper import flatten_command_data, flat_command_data
from adapters.shared.discord.validation import interaction_token
from adapters.inbound.discord.snowflake import snowflake, timestamp_ms
from adapters.inbound.discord.history import history_job


def wire_data(value) -> CommandData:
    """Discordのコマンドを検証し、実行送信用の平坦なdataへ変換する。"""
    return flatten_command_data(value)


def prepare(interaction, config, *, now=None) -> CommandMessage:
    """Interactionから必要な項目を抽出し、実行期限を含む実行メッセージを作る。"""
    receipt = history_job(interaction)
    created = int(time.time() if now is None else now)
    roles = interaction["member"].get("roles", [])
    if not isinstance(roles, list):
        raise ValueError("Invalid member roles")
    return decode_message({
        "kind": "command",
        "id": receipt["id"],
        "timestamp": receipt["timestamp"],
        "guild_id": receipt["guild_id"],
        "channel_id": receipt["channel_id"],
        "application_id": config.application_id,
        "token": interaction_token(interaction.get("token")),
        "roles": [snowflake(role) for role in roles],
        "data": wire_data(interaction["data"]),
        "created_at": created,
        "deadline": min(created + 840, receipt["timestamp"] // 1000 + 840),
    })


def decode_message(value: object) -> CommandMessage:
    """コマンドメッセージの属性・ID・時刻・返信情報と平坦なdataを検証する。"""
    if not isinstance(value, dict) or value.get("kind") != "command":
        raise ValueError("Unsupported command envelope")
    fields = {
        "kind",
        "id",
        "timestamp",
        "guild_id",
        "channel_id",
        "application_id",
        "token",
        "roles",
        "created_at",
        "deadline",
        "data",
    }
    if set(value) != fields:
        raise ValueError("Unexpected command envelope fields")
    for name in ("id", "guild_id", "channel_id", "application_id"):
        snowflake(value.get(name))
    interaction_token(value.get("token"))
    for name in ("timestamp", "created_at", "deadline"):
        if type(value.get(name)) is not int or value[name] < 0:
            raise ValueError("Invalid command time")
    if value["timestamp"] != timestamp_ms(value["id"]):
        raise ValueError("Invalid interaction timestamp")
    if value["deadline"] > min(value["created_at"] + 840, value["timestamp"] // 1000 + 840):
        raise ValueError("Invalid command deadline")
    if not isinstance(value.get("roles"), list):
        raise ValueError("Invalid command roles")
    for role in value["roles"]:
        snowflake(role)
    return {
        **value,
        "data": flat_command_data(value.get("data")),
    }



def command_input(job):
    from application.dto.command_execution_dto import CommandExecutionInput
    from adapters.inbound.discord.command_mapper import map_command
    mapped = map_command(job["data"])
    return CommandExecutionInput(job, mapped.command, failure=mapped.failure,
                                 message_menu=mapped.message_menu, action=mapped.action)
