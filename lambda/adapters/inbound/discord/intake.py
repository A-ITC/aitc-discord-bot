"""Translate the HTTP command to the common receipt use case."""
from application.dto.command_intake_dto import CommandIntakeInput
from application.usecases.command_intake_usecase import CommandIntakeUseCase
from application.mappers.history_identity_mapper import history_identity
from adapters.inbound.http.responses import RequestError
from application.support.diagnostics import job_fields, set_context


def accept(interaction, config, receipt, dependencies):
    """入力をSQS用に変換し、仮応答・履歴保存・キュー投入を受付処理へ委譲する。"""
    try:
        message = dependencies.prepare(interaction, config)
    except ValueError:
        raise RequestError(400, "invalid_command_context") from None
    usecase = CommandIntakeUseCase(history=dependencies.history, queue=dependencies.queue,
                                  responder=dependencies.responder)
    # Preserve the business intake result for the HTTP summary, independently of 202.
    set_context(**job_fields(message))
    try:
        result = usecase.execute(CommandIntakeInput(message, history_identity(receipt)))
    except Exception:
        set_context(intake_status="callback_failed", stage="callback")
        raise
    set_context(intake_status=result.status, stage=result.status)
    return None
