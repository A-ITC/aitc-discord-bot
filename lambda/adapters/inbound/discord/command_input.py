"""Minimal flat command envelopes. No business interpretation at intake."""
import time
from typing import Any

from adapters.config import Config
from application.dto.command_request import CommandData, CommandMessage

from adapters.inbound.discord.command_mapper import flatten_command_data, flat_command_data
from adapters.shared.discord.validation import interaction_token
from adapters.inbound.discord.snowflake import snowflake, timestamp_ms
from adapters.inbound.discord.history import history_job


def wire_data(value: object) -> CommandData:
    """Discordのコマンドを検証し、実行送信用の平坦なdataへ変換する。"""
    # 1. コマンドの階層と引数の型を検証し、平坦な名前と引数辞書にする。
    return flatten_command_data(value)


def prepare(interaction: dict[str, Any], config: Config, *, now: float | None = None) -> CommandMessage:
    """Interactionから必要な項目を抽出し、実行期限を含む実行メッセージを作る。"""
    # 1. 履歴用の識別情報を検証し、受付時刻を取得する。
    receipt = history_job(interaction)
    created = int(time.time() if now is None else now)
    # 2. 実行者のロール情報が配列であることを確認する。
    roles = interaction["member"].get("roles", [])
    if not isinstance(roles, list):
        raise ValueError("Invalid member roles")
    # 3. ID・Token・引数を正規化し、有効期限付きのメッセージを組み立てて再検証する。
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
    # 1. メッセージが利用者コマンドの辞書であり、定義済みの属性だけを持つことを確認する。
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
    # 2. 各IDと返信TokenがDiscordの形式に従うことを確認する。
    for name in ("id", "guild_id", "channel_id", "application_id"):
        snowflake(value.get(name))
    interaction_token(value.get("token"))
    # 3. 時刻が非負の整数であり、生成時刻と実行期限が矛盾しないことを確認する。
    for name in ("timestamp", "created_at", "deadline"):
        if type(value.get(name)) is not int or value[name] < 0:
            raise ValueError("Invalid command time")
    if value["timestamp"] != timestamp_ms(value["id"]):
        raise ValueError("Invalid interaction timestamp")
    if value["deadline"] > min(value["created_at"] + 840, value["timestamp"] // 1000 + 840):
        raise ValueError("Invalid command deadline")
    # 4. ロール一覧の形式と各ロールIDを検証する。
    if not isinstance(value.get("roles"), list):
        raise ValueError("Invalid command roles")
    for role in value["roles"]:
        snowflake(role)
    # 5. 平坦なコマンド情報も検証し、入力を変更せずに正規化済みの辞書を返す。
    return {
        **value,
        "data": flat_command_data(value.get("data")),
    }



def command_input(job: CommandMessage):
    """検証済みメッセージを共通実行用の入力DTOへ変換する。"""
    # 1. 実行用のDTOとコマンド変換処理を必要になった時点で読み込む。
    from application.dto.command_execution_dto import CommandExecutionInput
    from adapters.inbound.discord.command_mapper import map_command
    # 2. コマンドと検証エラー・監査用操作情報を、共通実行用DTOへまとめる。
    mapped = map_command(job["data"])
    return CommandExecutionInput(job, mapped.command, failure=mapped.failure,
                                 message_menu=mapped.message_menu, action=mapped.action)
