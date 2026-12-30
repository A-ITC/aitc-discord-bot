"""Minimal flat command envelopes. No business interpretation at intake."""

import time
from typing import TYPE_CHECKING, Any

from adapters.config import Config
from application.dto.command_request import CommandData, CommandMessageBody
from application.messages.command_message import CommandMessage

from adapters.inbound.discord.command_mapper import flatten_command_data
from adapters.inbound.discord.history import history_job
from domain.value_objects.command import CommandActor
from domain.value_objects.discord_id import DiscordId

if TYPE_CHECKING:
    from application.dto.command_execution_dto import CommandExecutionInput


def wire_data(value: object) -> CommandData:
    """Discordのコマンドを検証し、実行送信用の平坦なdataへ変換する。"""
    # 1. コマンドの階層と引数の型を検証し、平坦な名前と引数辞書にする。
    return flatten_command_data(value)


def prepare(
    interaction: dict[str, Any], config: Config, *, now: float | None = None
) -> CommandMessageBody:
    """Interactionから必要な項目を抽出し、実行期限を含む実行メッセージを作る。"""
    # 1. 履歴用の識別情報を検証し、受付時刻を取得する。
    receipt = history_job(interaction)
    created = int(time.time() if now is None else now)
    # 2. 実行者のロール情報が配列であることを確認する。
    roles = interaction["member"].get("roles", [])
    if not isinstance(roles, list):
        raise ValueError("Invalid member roles")
    # 3. ID・Token・引数を正規化し、有効期限付きのメッセージを組み立てて再検証する。
    return CommandMessage.create(
        id=receipt["id"],
        guild_id=receipt["guild_id"],
        channel_id=receipt["channel_id"],
        application_id=config.application_id,
        token=interaction.get("token"),
        roles=roles,
        data=wire_data(interaction["data"]),
        created_at=created,
    ).to_mapping()


def decode_message(value: object) -> CommandMessageBody:
    """コマンドメッセージの属性・ID・時刻・返信情報と平坦なdataを検証する。"""
    return CommandMessage.from_mapping(value).to_mapping()


def command_input(
    job: CommandMessageBody, *, member: dict[str, Any] | None = None
) -> "CommandExecutionInput":
    """検証済みメッセージを共通実行用の入力DTOへ変換する。"""
    # 1. 実行用のDTOとコマンド変換処理を必要になった時点で読み込む。
    from application.dto.command_execution_dto import CommandExecutionInput
    from adapters.inbound.discord.command_mapper import map_command

    # 2. コマンドと検証エラー・監査用操作情報を、共通実行用DTOへまとめる。
    mapped = map_command(job["data"])
    actor = None
    # おみくじでは、押下元の投稿者ではなく今回の実行者の名前を使う。
    if mapped.action.command == "omikuji" and member is not None:
        user = member.get("user")
        if isinstance(user, dict):
            user_id, username = user.get("id"), user.get("username")
            if DiscordId.is_valid(user_id) and isinstance(username, str) and username:
                actor = CommandActor(user_id, username)
    return CommandExecutionInput(
        job,
        mapped.command,
        failure=mapped.failure,
        message_menu=mapped.message_menu,
        action=mapped.action,
        actor=actor,
    )
