"""Safe, stable metadata for every accepted application command."""

from typing import Any

from application.dto.command_request import CommandMessageBody
from domain.value_objects.discord_id import DiscordId
from domain.value_objects.history_identity import HistoryIdentity
from adapters.inbound.http.responses import RequestError
from adapters.inbound.discord.command_mapper import (
    command_action as mapped_action,
    flatten_command_data,
)


def command_action(data: object) -> dict[str, str]:
    """Discordのコマンドを検証し、履歴用の操作名を辞書で返す。"""
    # 1. コマンドを平坦化して監査用操作情報に変換し、形式不正はHTTP 400にする。
    try:
        action = mapped_action(flatten_command_data(data))
    except ValueError:
        raise RequestError(400, "invalid_command_context") from None
    # 2. 引数値を含めず、履歴へ保存するコマンド名とサブコマンド名だけを返す。
    return {
        "command": action.command,
        "sub_command": action.sub_command,
    }


def message_identity(message: CommandMessageBody) -> HistoryIdentity:
    """受信境界で、検証済みメッセージから資格情報を持たない識別情報を作る。"""
    # 1. 実行メッセージと監査用操作情報から、返信資格情報を除いた履歴識別子を作る。
    from application.mappers.history_identity_mapper import (
        execution_job,
        history_identity,
    )

    return history_identity(execution_job(message, mapped_action(message["data"])))


def history_job(interaction: dict[str, Any]) -> dict[str, object]:
    """実行元のIDを検証し、操作名と生成時刻を含む履歴用データを作る。"""
    # 1. Interaction・サーバー・チャンネルの各IDがDiscordの形式に従うことを確認する。
    values = {name: interaction.get(name) for name in ("id", "guild_id", "channel_id")}
    if any(not DiscordId.is_valid(value) for value in values.values()):
        raise RequestError(400, "invalid_command_context")
    # 2. 操作名とID由来の生成時刻を加え、引数値を保存しない履歴用データを返す。
    return {
        **values,
        "action": command_action(interaction["data"]),
        "timestamp": DiscordId(values["id"]).timestamp_ms,
        "args": {},
    }
