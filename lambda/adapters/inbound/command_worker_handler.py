"""SQS entry point for command and scheduled messages."""
import json
import logging
import os
import time

from adapters import aws_runtime as runtime
from adapters.inbound.sqs.worker_input import worker_input
from application.support.diagnostics import (
    context_fields, emit, elapsed_ms, job_fields, log_context, logger, reason_code, remaining_ms, set_context,
)
from domain.errors import Retryable

LOGGER = logger("discord_bot.gatcha")


def lambda_handler(event, context):
    """SQSレコードを検証してワーカーへ渡し、再試行が必要なメッセージIDを返す。"""
    with log_context(inherit=False, request_id=getattr(context, "aws_request_id", None), stage="event_validation"):
        started = time.perf_counter()
        if (not isinstance(event, dict) or not isinstance(event.get("Records"), list)
                or any(not isinstance(r, dict) or not isinstance(r.get("messageId"), str) for r in event["Records"])):
            emit(LOGGER, logging.ERROR, "worker_event_failed", reason_code="invalid_event", duration_ms=elapsed_ms(started))
            raise RuntimeError("worker_invalid_event") from None
        set_context(stage="initialization")
        try:
            from composition import worker_service
            repositories, _, session = runtime.aws()
            service = worker_service(repositories, session, set(os.environ["ALLOWED_GUILD_IDS"].split(",")),
                remaining_millis=getattr(context, "get_remaining_time_in_millis", None))
        except Exception as error:
            emit(LOGGER, logging.ERROR, "worker_initialization_failed", error=error,
                 reason_code="initialization_failed", duration_ms=elapsed_ms(started), remaining_ms=remaining_ms(context))
            # Preserve whole-batch retry without letting the runtime print a provider's exception message.
            raise RuntimeError("worker_initialization_failed") from None
        failures = []
        for record in event["Records"]:
            attributes = record.get("attributes", {})
            count = attributes.get("ApproximateReceiveCount") if isinstance(attributes, dict) else None
            count = int(count) if isinstance(count, str) and count.isascii() and count.isdecimal() and len(count) <= 9 else None
            with log_context(message_id=record.get("messageId"), receive_count=count, stage="event_validation"):
                record_started = time.perf_counter()
                try:
                    if record.get("eventSource") != "aws:sqs":
                        raise ValueError("Expected SQS event")
                    from adapters.inbound.discord.interactions import _unique_object, _reject_constant
                    set_context(stage="json_parse")
                    job = json.loads(record["body"], object_pairs_hook=_unique_object, parse_constant=_reject_constant)
                    set_context(stage="message_validation")
                    request = worker_input(job)
                    # Bind identifiers only after validating the complete message.
                    set_context(**job_fields(request.job, request.action), stage="execute")
                    service.execute(request)
                    emit(LOGGER, logging.INFO, "record_completed", processing_status="processed",
                         duration_ms=elapsed_ms(record_started), remaining_ms=remaining_ms(context))
                except Exception as error:
                    stage = context_fields().get("stage")
                    fallback = {"json_parse": "invalid_json", "message_validation": "invalid_message",
                                "event_validation": "invalid_event"}.get(stage, "internal_error")
                    reason = reason_code(error, fallback)
                    emit(LOGGER, logging.WARNING if isinstance(error, Retryable) or reason == "aws_throttled" else logging.ERROR,
                         "record_failed", error=error, reason_code=reason,
                         processing_status="retry", duration_ms=elapsed_ms(record_started), remaining_ms=remaining_ms(context))
                    failures.append({"itemIdentifier": record["messageId"]})
        return {"batchItemFailures": failures}
