"""通常コマンドをAPPLICATION_COMMANDのUsecase入力へ変換する。"""

from collections.abc import Callable
from typing import Any

from adapters.config import Config
from adapters.inbound.discord.dependencies import IntakeDependencies
from application.dto.command_request import CommandRequest
from application.dto.discord_slash_command_usecase_dto import (
    DiscordSlashCommandUseCaseInput,
)
from application.services.mail_command_service import MailCommandService
from application.usecases.discord_slash_command_usecase import (
    DiscordSlashCommandUseCase,
)
from application.mappers.history_identity_mapper import history_identity
from adapters.inbound.discord.command_input import command_input
from adapters.inbound.http.responses import RequestError
from domain.value_objects.application_command_type import ApplicationCommandType
from domain.value_objects.announcement_type import SCHEDULED_POST


def accept(
    interaction: dict[str, Any],
    config: Config,
    receipt: dict[str, Any],
    dependencies: IntakeDependencies,
) -> None:
    """入力を正規化し、仮応答・履歴保存・実行・最終返信を委譲する。"""
    # 1. 受信内容を実行メッセージへ正規化し、形式不正はHTTP 400に変換する。
    try:
        message = dependencies.prepare(interaction, config)
    except ValueError:
        raise RequestError(400, "invalid_command_context") from None
    # 2. 履歴識別子・返信の公開範囲・実行内容を通常コマンドの要求へまとめる。
    request = CommandRequest(
        message,
        history_identity(receipt),
        public_reply=(
            message["data"]["type"] == ApplicationCommandType.CHAT_INPUT.value
            and message["data"]["name"] != SCHEDULED_POST
        ),
        command=command_input(message, member=interaction["member"]),
    )
    # 3. 専用DTOでUsecaseへ渡し、Callback経由で応答するため同期応答の本文は返さない。
    slash_command_usecase(dependencies).execute(
        DiscordSlashCommandUseCaseInput(request)
    )
    return None


def slash_command_usecase(
    dependencies: IntakeDependencies,
    *,
    mail_command: Callable[[], MailCommandService] | None = None,
) -> DiscordSlashCommandUseCase:
    """通常コマンドとmailで共通のUsecaseに必要な依存を渡す。"""
    # 1. 履歴・実行処理・mailの遅延取得と応答先をUsecaseへ注入する。
    return DiscordSlashCommandUseCase(
        history=dependencies.history,
        executor=dependencies.executor,
        responder=dependencies.responder,
        remaining_millis=dependencies.remaining_millis,
        mail_command=mail_command,
    )
