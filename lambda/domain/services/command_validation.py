"""Reusable checks; each strategy chooses its own input contract."""
from __future__ import annotations
from typing import TYPE_CHECKING

from domain.errors import InvalidCommand
from domain.services.gatcha_rules import ADMIN_ROLE_ID
from ports.identifier_validator import IdentifierValidator

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping
    from typing import Any
    from domain.value_objects.command import CommandContext
    from ports.gatcha import WorkReader

def option_names(options: Mapping[str, Any], required: Iterable[str] = (), optional: Iterable[str] = ()):
    """指定された引数名の過不足を検証する。"""
    names = set(options)
    if not set(required) <= names or names - set(required) - set(optional):
        raise InvalidCommand("コマンド引数が不正です。必要な引数を指定してください。")

def source_guild(value: object, identifiers: IdentifierValidator):
    """登録元サーバーのIDを解決して検証する。"""
    return identifiers.validate(value() if callable(value) else value)

def management(context: CommandContext, source: str):
    """登録元サーバーと管理者ロールを確認する。"""
    if context.guild_id != source or ADMIN_ROLE_ID not in context.roles:
        raise InvalidCommand("AITCサーバーの指定管理者ロールが必要です。")

def selected_source(options: Mapping[str, Any]):
    """選択された登録元を検証する。"""
    if options.get("server", "aitc") != "aitc":
        raise InvalidCommand("登録元のサーバーはaitcを指定してください。")

def destination_guild(value: object, allowed: Collection[str], identifiers: IdentifierValidator):
    """投稿先サーバーが許可されていることを検証する。"""
    guild = identifiers.validate(value)
    if guild not in allowed:
        raise InvalidCommand("投稿先は許可済みサーバーから指定してください。")
    return guild

def message_target(options: Mapping[str, Any], context: CommandContext, identifiers: IdentifierValidator):
    """メッセージメニューの対象IDを検証する。"""
    if not context.message_menu:
        raise InvalidCommand("メッセージメニューから実行してください。")
    option_names(options, {"message_id"})
    return identifiers.validate(options["message_id"])

def text_channel(reader: WorkReader, channel_id: str, guild_id: str):
    """対象サーバーのテキストチャンネルかを検証する。"""
    channel = reader.channel(channel_id)
    if channel.guild_id != guild_id or not channel.is_text:
        raise InvalidCommand("対象サーバーのテキストチャンネルを指定してください。スレッドは対象外です。")
    return channel

def require_applied(applied: bool):
    """管理操作が適用されたことを確認する。"""
    if not applied:
        raise InvalidCommand("より新しい管理操作が反映済みのため、この操作は適用しませんでした。")
