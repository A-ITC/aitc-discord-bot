"""Compatibility decoder for command messages remaining in SQS."""

from __future__ import annotations
from typing import TYPE_CHECKING

from adapters.inbound.discord.command_input import (
    decode_message as decode_message,
    prepare as prepare,
    wire_data as wire_data,
)

if TYPE_CHECKING:
    from application.dto.command_request import CommandMessageBody


def execution_job(message: CommandMessageBody) -> dict[str, object]:
    """引数値をコピーせず、履歴用の操作名を持つ内部実行データへ変換する。"""
    from adapters.inbound.discord.command_mapper import command_action
    from application.mappers.history_identity_mapper import (
        execution_job as normalized_job,
    )

    return normalized_job(message, command_action(message["data"]))
