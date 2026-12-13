"""Versioned, minimal command envelopes. No business interpretation at intake."""
import math
import time
from application.dto.command_intake_dto import CommandData, CommandMessage

from adapters.inbound.discord.interaction_types import command_data
from adapters.shared.discord.application_command_type import ApplicationCommandType
from adapters.shared.discord.command_option_type import CommandOptionType
from adapters.shared.discord.validation import interaction_token
from adapters.inbound.discord.snowflake import snowflake, timestamp_ms
from adapters.inbound.discord.history import history_job


def _name(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 32:
        raise ValueError("Invalid command name")
    return value


def _options(values, depth=0):
    if not isinstance(values, list) or len(values) > 25 or depth > 3:
        raise ValueError("Invalid command options")
    result = []
    for item in values:
        if not isinstance(item, dict):
            raise ValueError("Invalid command option")
        option = {"name": _name(item.get("name")), "type": CommandOptionType(item.get("type")).value}
        if "options" in item:
            option["options"] = _options(item["options"], depth + 1)
        if "value" in item:
            value = item["value"]
            if type(value) not in (str, int, float, bool) or (type(value) is float and not math.isfinite(value)):
                raise ValueError("Invalid option value")
            option["value"] = value
        result.append(option)
    return result


def wire_data(value) -> CommandData:
    data = command_data(value)
    result = {"type": data["type"].value, "name": _name(data.get("name"))}
    if "options" in data:
        result["options"] = _options(data["options"])
    if "target_id" in data:
        if not isinstance(data["target_id"], str):
            raise ValueError("Invalid target ID")
        result["target_id"] = data["target_id"]
    return result


def prepare(interaction, config, *, now=None) -> CommandMessage:
    receipt = history_job(interaction)
    created = int(time.time() if now is None else now)
    roles = interaction["member"].get("roles", [])
    if not isinstance(roles, list):
        raise ValueError("Invalid member roles")
    return decode_message({
        "version": 1, "kind": "command", "id": receipt["id"], "timestamp": receipt["timestamp"],
        "guild_id": receipt["guild_id"], "channel_id": receipt["channel_id"],
        "application_id": config.application_id, "token": interaction_token(interaction.get("token")),
        "roles": [snowflake(role) for role in roles], "data": wire_data(interaction["data"]),
        "created_at": created, "deadline": min(created + 840, receipt["timestamp"] // 1000 + 840),
    })


def decode_message(value: object) -> CommandMessage:
    if not isinstance(value, dict) or type(value.get("version")) is not int or value["version"] != 1 or value.get("kind") != "command":
        raise ValueError("Unsupported command envelope")
    fields = {"version", "kind", "id", "timestamp", "guild_id", "channel_id", "application_id",
              "token", "roles", "created_at", "deadline", "data"}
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
    data = wire_data(value.get("data"))
    # Decode is stricter than extraction: no unrecognized or resolved data crosses the boundary.
    if data != value["data"] or type(value["data"].get("type")) is not int:
        raise ValueError("Unexpected command data")
    return {**value, "data": data}


def execution_job(message):
    """Only safe path metadata is added for persistence, never raw option values."""
    from adapters.inbound.discord.command_mapper import command_action
    from application.mappers.history_identity_mapper import execution_job as normalized_job
    return normalized_job(message, command_action(message["data"]))
