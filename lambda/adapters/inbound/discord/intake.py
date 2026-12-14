"""Translate the HTTP command to the common receipt use case."""
from application.dto.command_intake_dto import CommandIntakeInput
from application.usecases.command_intake_usecase import CommandIntakeUseCase
from application.mappers.history_identity_mapper import history_identity
from adapters.inbound.http.responses import RequestError
from adapters.shared.discord.application_command_type import ApplicationCommandType


def accept(interaction, config, receipt, dependencies):
    """入力をSQS用に変換し、仮応答・履歴保存・キュー投入を受付処理へ委譲する。"""
    try:
        message = dependencies.prepare(interaction, config)
    except ValueError:
        raise RequestError(400, "invalid_command_context") from None
    usecase = CommandIntakeUseCase(history=dependencies.history, queue=dependencies.queue,
                                  responder=dependencies.responder)
    usecase.execute(CommandIntakeInput(message, history_identity(receipt),
        public_reply=message["data"]["type"] == ApplicationCommandType.CHAT_INPUT.value))
    return None
