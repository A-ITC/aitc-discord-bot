"""Pure command validation, schedule parsing and random selection."""
from datetime import datetime, timezone, timedelta
import random
import re

from ..config import SNOWFLAKE
from ..commands.history import command_action
from ..interaction_types import command_data, command_options
from ..valueobjects.application_command_type import ApplicationCommandType
from ..valueobjects.command_option_type import CommandOptionType
from .errors import InvalidCommand
from .valueobjects.weekday import Weekday
from .valueobjects.work import Work

ADMIN_ROLE_ID = "840827308251283456"
JST = timezone(timedelta(hours=9))


def snowflake(value):
    if not isinstance(value, str) or not SNOWFLAKE.fullmatch(value):
        raise InvalidCommand("IDは文字列のDiscord IDを指定してください。")
    return value


def interaction_token(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,256}", value):
        raise InvalidCommand("Interaction Tokenが不正です。")
    return value


def schedule(day, hour):
    weekday = Weekday(day)
    if type(hour) is not int or not 0 <= hour <= 23:
        raise InvalidCommand("時刻は00:00〜23:00の選択肢から指定してください。")
    return [{"day": weekday.index, "hour": hour}]


def option_map(values, allowed):
    try:
        values = command_options(values)
    except (ValueError, RecursionError):
        raise InvalidCommand("コマンド引数が不正です。") from None
    result = {}
    for item in values:
        if not isinstance(item.get("name"), str) or item["name"] not in allowed or item["name"] in result:
            raise InvalidCommand("コマンド引数が不正です。")
        result[item["name"]] = item
    return result


def selected_source(options, source_guild):
    server = options.get("server", {"type": CommandOptionType.STRING, "value": "aitc"})
    if server["type"] != CommandOptionType.STRING or server.get("value") != "aitc":
        raise InvalidCommand("登録元のサーバーはaitcを指定してください。")
    return source_guild


def command(interaction, source_guild, allowed_guilds, now):
    try:
        data = command_data(interaction.get("data"))
    except (ValueError, RecursionError):
        raise InvalidCommand("コマンド引数が不正です。") from None
    args = {}
    if data["type"] == ApplicationCommandType.MESSAGE and data["name"] in ("gatcha register", "gatcha remove"):
        action = data["name"].split()[1]
        args["message_id"] = snowflake(data.get("target_id"))
    elif data["type"] == ApplicationCommandType.CHAT_INPUT and data["name"] == "gatcha":
        top = option_map(data.get("options", []), {"draw", "channel", "timer"})
        if len(top) != 1:
            raise InvalidCommand("サブコマンドを指定してください。")
        group, entry = next(iter(top.items()))
        if group == "draw" and entry["type"] == CommandOptionType.SUB_COMMAND:
            options = option_map(entry.get("options", []), {"server"})
            source_guild = selected_source(options, source_guild)
            action = "draw"
        else:
            if entry["type"] != CommandOptionType.SUB_COMMAND_GROUP or group not in ("channel", "timer"):
                raise InvalidCommand("未対応のサブコマンドです。")
            names = {"add", "remove"} if group == "channel" else {"config", "remove"}
            children = option_map(entry.get("options", []), names)
            if len(children) != 1:
                raise InvalidCommand("サブコマンドを指定してください。")
            child, entry = next(iter(children.items()))
            if entry["type"] != CommandOptionType.SUB_COMMAND:
                raise InvalidCommand("コマンド引数が不正です。")
            action = f"{group}_{child}"
            names = {"guild", "channel", "day", "hour"} if action == "timer_config" else {"guild"} if group == "timer" else set()
            options = option_map(entry.get("options", []), names | ({"server"} if action == "timer_config" else set()))
            if action == "timer_config":
                source_guild = selected_source(options, source_guild)
                options.pop("server", None)
            if set(options) != names:
                raise InvalidCommand("必要な引数を指定してください。")
            for name, item in options.items():
                expected_type, value_type = (CommandOptionType.INTEGER, int) if name == "hour" else (CommandOptionType.STRING, str)
                if item["type"] != expected_type or type(item.get("value")) is not value_type:
                    raise InvalidCommand("引数の型が不正です。")
                args[name] = item["value"]
            if group == "timer":
                args["guild"] = snowflake(args["guild"])
                if args["guild"] not in allowed_guilds:
                    raise InvalidCommand("投稿先は許可済みサーバーから指定してください。")
                if action == "timer_config":
                    args["channel"] = snowflake(args["channel"])
                    args["slots"] = schedule(args.pop("day"), args.pop("hour"))
    else:
        raise InvalidCommand("未対応のコマンドです。")
    if action != "draw":
        roles = interaction.get("member", {}).get("roles", [])
        if interaction["guild_id"] != source_guild or not isinstance(roles, list) or ADMIN_ROLE_ID not in roles:
            raise InvalidCommand("AITCサーバーの指定管理者ロールが必要です。")
    token = interaction_token(interaction.get("token"))
    interaction_id = snowflake(interaction.get("id"))
    return {
        "id": interaction_id, "action": command_action(data), "source_guild_id": source_guild,
        "guild_id": snowflake(interaction["guild_id"]),
        "channel_id": snowflake(interaction.get("channel_id")),
        "token": token, "application_id": snowflake(interaction["application_id"]),
        # Discord's interaction creation time is stable even when intake is retried.
        "timestamp": (int(interaction_id) >> 22) + 1420070400000,
        "created_at": int(now), "deadline": int(now) + 840, "args": args,
    }


def candidates(works: list[Work], channels: set[str], recent: list[str], skipped=()) -> list[Work]:
    live = [w for w in works if w.active and w.channel_id in channels]
    excluded = set(recent) if len(live) > 10 else set()
    return [w for w in live if w.message_id not in excluded and w.message_id not in skipped]


def choose(values):
    return random.SystemRandom().choice(values)


def source_url(guild, channel, message):
    return f"https://discord.com/channels/{snowflake(guild)}/{snowflake(channel)}/{snowflake(message)}"


def scheduled_timestamp(value):
    if not isinstance(value, str):
        raise InvalidCommand("Missing scheduled_time")
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None or stamp.minute or stamp.second or stamp.microsecond:
        raise InvalidCommand("Expected an hourly scheduled_time")
    return stamp
