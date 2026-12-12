"""Translate the HTTP command to the common receipt use case."""
from application.dto.command_intake_dto import CommandIntakeInput
from application.usecases.command_intake_usecase import CommandIntakeUseCase
from adapters.inbound.http.responses import RequestError
import logging

LOGGER = logging.getLogger("discord_bot.gatcha")


def accept(interaction, config, receipt, dependencies):
    try:
        message = dependencies.prepare(interaction, config)
    except ValueError:
        raise RequestError(400, "invalid_command_context") from None
    usecase = CommandIntakeUseCase(history=dependencies.history, queue=dependencies.queue,
                                  responder=dependencies.responder)
    try:
        usecase.execute(CommandIntakeInput(message))
    except Exception as error:
        LOGGER.error("intake stage=callback exception_type=%s discord_status=%s discord_code=%s",
                     type(error).__name__, getattr(error, "status", None), getattr(error, "code", None))
        raise
    return None
