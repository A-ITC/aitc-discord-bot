"""Versioned, minimal command envelopes. No business interpretation at intake."""
import math
import time
from typing import Literal, Required, TypedDict

from ..interaction_types import command_data
from ..valueobjects.application_command_type import ApplicationCommandType
from ..valueobjects.command_option_type import CommandOptionType
from ..gatcha.domain import interaction_token, snowflake
from .history import history_job


class CommandData(TypedDict, total=False):
    type: Required[int]
    name: Required[str]
    options: list[dict]
    target_id: str


class CommandMessage(TypedDict):
    version: Literal[1]
    kind: Literal["command"]
    id: str
    timestamp: int
    guild_id: str
    channel_id: str
    application_id: str
    token: str
    roles: list[str]
    created_at: int
    deadline: int
    data: CommandData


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
    if value["timestamp"] != (int(value["id"]) >> 22) + 1420070400000:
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
    from .history import command_action
    return {**message, "action": command_action(message["data"]), "args": {}}


def normalize_context_menu(data):
    if data["type"] == ApplicationCommandType.MESSAGE.value and data["name"] in ("gatcha register", "gatcha remove"):
        return {"type": ApplicationCommandType.CHAT_INPUT.value, "name": "gatcha",
                "options": [{"type": CommandOptionType.SUB_COMMAND.value, "name": data["name"].split()[1]}]}
    return data
