"""Translate Discord command options into the stable queue contract."""
from ..interaction_types import command_data
from ..valueobjects.application_command_type import ApplicationCommandType
from ..valueobjects.command_option_type import CommandOptionType
from .domain import ADMIN_ROLE_ID, interaction_token, schedule, snowflake
from .errors import InvalidCommand
from .jobs import Job, decode_job


def option_map(values, allowed):
    """Options have already been normalized by command_data."""
    result = {}
    for item in values:
        name = item.get("name")
        if not isinstance(name, str) or name not in allowed or name in result:
            raise InvalidCommand("コマンド引数が不正です。")
        result[name] = item
    return result


def only_option(values, allowed):
    options = option_map(values, allowed)
    if len(options) != 1:
        raise InvalidCommand("サブコマンドを指定してください。")
    return next(iter(options.items()))


def selected_source(options, source_guild):
    server = options.get("server", {"type": CommandOptionType.STRING, "value": "aitc"})
    if server["type"] != CommandOptionType.STRING or server.get("value") != "aitc":
        raise InvalidCommand("登録元のサーバーはaitcを指定してください。")
    return source_guild


def chat_operation(data):
    group, entry = only_option(data.get("options", []), {"draw", "channel", "timer"})
    if group == "draw" and entry["type"] == CommandOptionType.SUB_COMMAND:
        return "draw", entry.get("options", [])
    if group not in ("channel", "timer") or entry["type"] != CommandOptionType.SUB_COMMAND_GROUP:
        raise InvalidCommand("未対応のサブコマンドです。")
    children = {"add", "remove"} if group == "channel" else {"config", "remove"}
    child, entry = only_option(entry.get("options", []), children)
    if entry["type"] != CommandOptionType.SUB_COMMAND:
        raise InvalidCommand("コマンド引数が不正です。")
    return f"{group} {child}", entry.get("options", [])


def timer_arguments(action, options, allowed_guilds):
    names = {"guild", "channel", "day", "hour"} if action == "timer config" else {"guild"}
    if set(options) != names:
        raise InvalidCommand("必要な引数を指定してください。")
    args = {}
    for name, item in options.items():
        expected, value_type = (CommandOptionType.INTEGER, int) if name == "hour" else (CommandOptionType.STRING, str)
        if item["type"] != expected or type(item.get("value")) is not value_type:
            raise InvalidCommand("引数の型が不正です。")
        args[name] = item["value"]
    args["guild"] = snowflake(args["guild"])
    if args["guild"] not in allowed_guilds:
        raise InvalidCommand("投稿先は許可済みサーバーから指定してください。")
    if action == "timer config":
        args["channel"] = snowflake(args["channel"])
        args["slots"] = schedule(args.pop("day"), args.pop("hour"))
    return args


def parse_chat_command(data, source_guild, allowed_guilds):
    action, raw_options = chat_operation(data)
    allowed = {
        "draw": {"server"}, "channel add": set(), "channel remove": set(),
        "timer config": {"guild", "channel", "day", "hour", "server"}, "timer remove": {"guild"},
    }
    options = option_map(raw_options, allowed[action])
    if action in ("draw", "timer config"):
        selected_source(options, source_guild)
        options.pop("server", None)
    args = timer_arguments(action, options, allowed_guilds) if action.startswith("timer ") else {}
    return action, args


def require_management_role(interaction, source_guild):
    roles = interaction.get("member", {}).get("roles", [])
    if interaction["guild_id"] != source_guild or not isinstance(roles, list) or ADMIN_ROLE_ID not in roles:
        raise InvalidCommand("AITCサーバーの指定管理者ロールが必要です。")


def command(interaction, source_guild, allowed_guilds, now) -> Job:
    try:
        data = command_data(interaction.get("data"))
    except (ValueError, RecursionError):
        raise InvalidCommand("コマンド引数が不正です。") from None
    if data["type"] == ApplicationCommandType.MESSAGE and data["name"] in ("gatcha register", "gatcha remove"):
        action = data["name"].split()[1]
        args = {"message_id": snowflake(data.get("target_id"))}
    elif data["type"] == ApplicationCommandType.CHAT_INPUT and data["name"] == "gatcha":
        action, args = parse_chat_command(data, source_guild, allowed_guilds)
    else:
        raise InvalidCommand("未対応のコマンドです。")
    if action != "draw":
        require_management_role(interaction, source_guild)
    interaction_id = snowflake(interaction.get("id"))
    return decode_job({
        "id": interaction_id, "action": {"command": "gatcha", "sub_command": action},
        "source_guild_id": source_guild, "guild_id": snowflake(interaction["guild_id"]),
        "channel_id": snowflake(interaction.get("channel_id")), "token": interaction_token(interaction.get("token")),
        "application_id": snowflake(interaction["application_id"]),
        "timestamp": (int(interaction_id) >> 22) + 1420070400000,
        "created_at": int(now), "deadline": int(now) + 840, "args": args,
    })
