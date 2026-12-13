"""Reusable checks; each strategy chooses its own input contract."""
from domain.errors import InvalidCommand
from domain.services.gatcha_rules import ADMIN_ROLE_ID
from ports.identifier_validator import IdentifierValidator

def option_names(options, required=(), optional=()):
    names = set(options)
    if not set(required) <= names or names - set(required) - set(optional):
        raise InvalidCommand("コマンド引数が不正です。必要な引数を指定してください。")

def source_guild(value, identifiers: IdentifierValidator):
    return identifiers.validate(value() if callable(value) else value)

def management(context, source):
    if context.guild_id != source or ADMIN_ROLE_ID not in context.roles:
        raise InvalidCommand("AITCサーバーの指定管理者ロールが必要です。")

def selected_source(options):
    if options.get("server", "aitc") != "aitc":
        raise InvalidCommand("登録元のサーバーはaitcを指定してください。")

def destination_guild(value, allowed, identifiers: IdentifierValidator):
    guild = identifiers.validate(value)
    if guild not in allowed:
        raise InvalidCommand("投稿先は許可済みサーバーから指定してください。")
    return guild

def message_target(options, context, identifiers: IdentifierValidator):
    if not context.message_menu:
        raise InvalidCommand("メッセージメニューから実行してください。")
    option_names(options, {"message_id"})
    return identifiers.validate(options["message_id"])

def text_channel(reader, channel_id, guild_id):
    channel = reader.channel(channel_id)
    if channel.guild_id != guild_id or not channel.is_text:
        raise InvalidCommand("対象サーバーのテキストチャンネルを指定してください。スレッドは対象外です。")
    return channel

def require_applied(applied):
    if not applied:
        raise InvalidCommand("より新しい管理操作が反映済みのため、この操作は適用しませんでした。")
