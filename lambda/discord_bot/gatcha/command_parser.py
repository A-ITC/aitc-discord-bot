"""Worker-side argument validation helpers, shared by leaf strategies."""
from ..valueobjects.command_option_type import CommandOptionType
from .domain import ADMIN_ROLE_ID, schedule, snowflake
from .errors import InvalidCommand


def option_map(values, allowed):
    """Options have already been normalized by command_data."""
    result = {}
    for item in values:
        name = item.get("name")
        if not isinstance(name, str) or name not in allowed or name in result:
            raise InvalidCommand("コマンド引数が不正です。")
        result[name] = item
    return result


def selected_source(options, source_guild):
    server = options.get("server", {"type": CommandOptionType.STRING, "value": "aitc"})
    if server["type"] != CommandOptionType.STRING or server.get("value") != "aitc":
        raise InvalidCommand("登録元のサーバーはaitcを指定してください。")
    return source_guild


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


def require_management_role(interaction, source_guild):
    roles = interaction.get("member", {}).get("roles", [])
    if interaction["guild_id"] != source_guild or not isinstance(roles, list) or ADMIN_ROLE_ID not in roles:
        raise InvalidCommand("AITCサーバーの指定管理者ロールが必要です。")
