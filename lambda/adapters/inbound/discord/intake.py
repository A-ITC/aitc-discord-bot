"""Translate the HTTP command to the common receipt use case."""
from application.dto.handle_command_dto import HandleCommandInput
from application.usecases.handle_command_usecase import HandleCommandUseCase
from application.mappers.history_identity_mapper import history_identity
from adapters.inbound.discord.command_input import command_input
from adapters.inbound.http.responses import RequestError
from adapters.shared.discord.application_command_type import ApplicationCommandType


def accept(interaction, config, receipt, dependencies):
    """入力を正規化し、仮応答・履歴保存・実行・最終返信を委譲する。"""
    try:
        message = dependencies.prepare(interaction, config)
    except ValueError:
        raise RequestError(400, "invalid_command_context") from None
    usecase = HandleCommandUseCase(history=dependencies.history, execution=dependencies.execution,
                                  responder=dependencies.responder,
                                  remaining_millis=dependencies.remaining_millis)
    usecase.execute(HandleCommandInput(message, history_identity(receipt),
        public_reply=message["data"]["type"] == ApplicationCommandType.CHAT_INPUT.value,
        command=command_input(message)))
    return None
