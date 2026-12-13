"""Translate the HTTP command to the common receipt use case."""
from application.dto.command_intake_dto import CommandIntakeInput
from application.usecases.command_intake_usecase import CommandIntakeUseCase
from application.mappers.history_identity_mapper import history_identity
from adapters.inbound.http.responses import RequestError
import logging

LOGGER = logging.getLogger("discord_bot.gatcha")


def accept(interaction, config, receipt, dependencies):
    """入力をSQS用に変換し、仮応答・履歴保存・キュー投入を受付処理へ委譲する。"""
    try:
        message = dependencies.prepare(interaction, config)
    except ValueError:
        raise RequestError(400, "invalid_command_context") from None
    usecase = CommandIntakeUseCase(history=dependencies.history, queue=dependencies.queue,
                                  responder=dependencies.responder)
    try:
        usecase.execute(CommandIntakeInput(message, history_identity(receipt)))
    except Exception as error:
        LOGGER.error("intake stage=callback exception_type=%s", type(error).__name__)
        raise
    return None
