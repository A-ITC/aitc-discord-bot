"""Allowlisted JSON diagnostics. Never serialize inputs, exceptions or HTTP paths."""
from contextlib import contextmanager
from contextvars import ContextVar
import json
import logging
import math
import os
from pathlib import PurePath
import re
import time

_context = ContextVar("diagnostic_context", default=None)
COMMANDS = frozenset(("ping", "gatcha draw", "gatcha auto", "gatcha register", "gatcha remove",
    "gatcha channel add", "gatcha channel remove", "gatcha timer config", "gatcha timer remove"))
REASONS = frozenset("""
internal_error initialization_failed invalid_event invalid_json invalid_message invalid_command_context
invalid_body invalid_signature expired_signature invalid_options invalid_interaction unsupported_interaction
forbidden_context acknowledged ok guild_busy
invalid_command unsupported_command deadline_exceeded guild_not_allowed timer_changed completed
notification_expired notification_result_unknown notification_failed receipt_failed enqueue_unknown
intake_failure callback_failed record_failure error_reply_failed outside_window no_targets queued
discord_rate_limit discord_read_5xx discord_write_5xx read_transport discord_transport
invalid_read_response invalid_write_response response_too_large write_budget_exceeded preparation_budget
request_limit discord_upload_limit attachment_limit untrusted_attachment_url attachment_unavailable
delivery_in_progress job_busy execution_state_changed delivery_busy discord_delivery_unknown
worker_interrupted_during_send worker_interrupted_during_details_send
storage_or_worker_failure_after_send_started authentication_failed access_denied not_found
invalid_request rejected not_delivered aws_error aws_throttled duplicate terminal unknown_error
""".split())
_OPERATIONS = {**dict.fromkeys(("GetItem", "PutItem", "UpdateItem", "DeleteItem", "Query", "Scan",
    "BatchGetItem", "BatchWriteItem", "TransactWriteItems"), "dynamodb"),
    "SendMessage": "sqs", "GetParameter": "ssm", "Decrypt": "kms"}
_AWS_CODES = frozenset("""AccessDenied AccessDeniedException UnauthorizedOperation ValidationException
ResourceNotFoundException ResourceInUseException ConditionalCheckFailedException TransactionCanceledException
ProvisionedThroughputExceededException Throttling ThrottlingException ThrottledException
RequestLimitExceeded LimitExceededException InternalServerError InternalError ServiceUnavailable
ServiceUnavailableException RequestTimeout RequestTimeoutException ExpiredToken ExpiredTokenException
InvalidClientTokenId UnrecognizedClientException ParameterNotFound ParameterVersionNotFound
KMSAccessDeniedException KMSInvalidStateException InvalidKeyId QueueDoesNotExist
AWS.SimpleQueueService.NonExistentQueue InvalidAddress InvalidMessageContents InvalidSecurity
RequestThrottled OverLimit""".split())
_UUID = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
_SNOWFLAKE = r"[0-9]{17,20}"
_NUMBERS = frozenset(("duration_ms", "remaining_ms", "receive_count", "queued_count", "http_status",
    "discord_code", "retry_after_seconds", "scheduled_at", "line"))
_FLAGS = frozenset(("manual_review", "cold_start", "newly_acknowledged"))
_LABELS = frozenset(("event", "stage", "status", "business_status", "processing_status", "intake_status",
    "notification_status", "retry_scope", "operation", "method", "kind", "exception_type", "aws_service",
    "aws_operation", "aws_error_code"))


def logger(name):
    result = logging.getLogger(name)
    level = os.environ.get("LOG_LEVEL", "INFO")
    result.setLevel(level if level in ("DEBUG", "INFO", "WARNING", "ERROR") else "INFO")
    return result


def _matches(value, pattern):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def safe_fields(values):
    result = {}
    for key, value in values.items():
        if key in _NUMBERS and type(value) in (int, float) and 0 <= value <= 1e15 and math.isfinite(value):
            result[key] = value
        elif key in _FLAGS and type(value) is bool:
            result[key] = value
        elif key == "reason_code" and isinstance(value, str) and value in REASONS:
            result[key] = value
        elif key == "command" and isinstance(value, str) and value in COMMANDS:
            result[key] = value
        elif key in ("guild_id", "channel_id", "source_guild_id", "interaction_id") and _matches(value, _SNOWFLAKE):
            result[key] = value
        elif key == "job_id" and _matches(value, rf"(?:{_SNOWFLAKE}|[0-9a-f]{{24}})"):
            result[key] = value
        elif key in ("request_id", "message_id") and _matches(value, _UUID):
            result[key] = value
        elif key == "aws_request_id" and _matches(value, rf"(?:{_UUID}|[A-Za-z0-9]{{32,128}})"):
            result[key] = value
        elif key in _LABELS and _matches(value, r"[A-Za-z_][A-Za-z0-9_.]{0,95}"):
            result[key] = value
        elif key == "invalid_fields" and isinstance(value, list):
            # Values come from the transport's fixed field-name list.
            allowed = {"content", "embeds", "components", "flags", "message_reference", "allowed_mentions",
                       "nonce", "enforce_nonce", "attachments", "files", "sticker_ids", "poll", "type", "data"}
            result[key] = sorted(v for v in value if isinstance(v, str) and v in allowed)
    return result


def context_fields():
    return dict(_context.get() or {})


def set_context(**fields):
    _context.set({**{k: v for k, v in context_fields().items() if k not in fields}, **safe_fields(fields)})


@contextmanager
def log_context(*, inherit=True, **fields):
    previous = context_fields() if inherit else {}
    token = _context.set({**{k: v for k, v in previous.items() if k not in fields}, **safe_fields(fields)})
    try:
        yield
    finally:
        _context.reset(token)


def job_fields(job, action=None):
    fields = {"job_id": job.get("id"), "kind": job.get("kind"), "guild_id": job.get("guild_id"),
              "channel_id": job.get("channel_id"), "source_guild_id": job.get("source_guild_id"), "command": None}
    if action is not None:
        fields["command"] = " ".join(filter(None, (action.command, action.sub_command)))
    elif isinstance(job.get("action"), dict):
        fields["command"] = " ".join(v for v in (job["action"].get("command"), job["action"].get("sub_command"))
                                      if isinstance(v, str) and v)
    elif isinstance(job.get("data"), dict):
        fields["command"] = job["data"].get("name")
    return fields


def reason_code(error, fallback="unknown_error"):
    # Only exact, controlled reason strings are accepted; never stringify an exception.
    args = getattr(error, "args", ())
    if args and isinstance(args[0], str) and args[0] in REASONS:
        return args[0]
    reason = getattr(error, "reason", None)
    if isinstance(reason, str) and reason in REASONS:
        return reason
    response = getattr(error, "response", None)
    if isinstance(response, dict):
        details = response.get("Error")
        code = details.get("Code") if isinstance(details, dict) else None
        throttles = {"Throttling", "ThrottlingException", "ThrottledException", "RequestLimitExceeded",
                     "ProvisionedThroughputExceededException", "RequestThrottled"}
        return "aws_throttled" if isinstance(code, str) and code in throttles else "aws_error"
    return fallback


def error_fields(error):
    fields = {"exception_type": type(error).__name__}
    stack, tb = [], error.__traceback__
    while tb is not None:
        code = tb.tb_frame.f_code
        filename = PurePath(code.co_filename).name
        function = code.co_name
        if _matches(filename, r"[A-Za-z0-9_.-]{1,96}") and _matches(function, r"(?:[A-Za-z_][A-Za-z0-9_]{0,95}|<module>|<lambda>)"):
            stack.append({"file": filename, "line": tb.tb_lineno, "function": function})
        tb = tb.tb_next
    # Read provider diagnostics only, with bounded formats and fixed code/operation lists.
    response = getattr(error, "response", None)
    if isinstance(response, dict):
        operation = getattr(error, "operation_name", None)
        if isinstance(operation, str) and operation in _OPERATIONS:
            fields.update(aws_operation=operation, aws_service=_OPERATIONS[operation])
        details = response.get("Error")
        code = details.get("Code") if isinstance(details, dict) else None
        fields["aws_error_code"] = code if isinstance(code, str) and code in _AWS_CODES else "Other"
        metadata = response.get("ResponseMetadata")
        if isinstance(metadata, dict):
            fields["aws_request_id"] = metadata.get("RequestId")
    return {**safe_fields(fields), "stack": stack[-12:]}


def emit(log, level, event, *, error=None, **fields):
    record = {**context_fields(), **safe_fields(fields), "event": event, "level": logging.getLevelName(level)}
    if error is not None:
        record.update(error_fields(error))
    log.log(level, json.dumps(record, ensure_ascii=False, separators=(",", ":")))


def elapsed_ms(started):
    return round((time.perf_counter() - started) * 1000, 3)


def remaining_ms(context):
    callback = getattr(context, "get_remaining_time_in_millis", None)
    return callback() if callable(callback) else None
