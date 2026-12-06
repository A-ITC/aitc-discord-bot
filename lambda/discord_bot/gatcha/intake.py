"""Acknowledge Discord before initializing AWS clients or persisting a command."""
import logging
import time

from .domain import interaction_token
from .errors import InvalidCommand
from .errors import DiscordError
from .ports import IntakeDependencies
from .jobs import HistoryIdentity
from ..responses import message

LOGGER = logging.getLogger("discord_bot.gatcha")


def _log_failure(job_id, stage, error):
    # Never log exception text, webhook URLs, payloads or interaction tokens.
    LOGGER.error("gatcha intake job=%s stage=%s exception_type=%s discord_status=%s discord_code=%s",
                 job_id, stage, type(error).__name__,
                 error.status if isinstance(error, DiscordError) else None,
                 error.code if isinstance(error, DiscordError) else None)


def accept(interaction, config, receipt, dependencies: IntakeDependencies) -> dict | None:
    started = time.perf_counter()
    try:
        token = interaction_token(interaction.get("token"))
    except InvalidCommand as error:
        # An invalid callback token cannot be used; preserve the inline rejection/audit path.
        history = dependencies.history()
        history.receive(HistoryIdentity.from_job(receipt))
        history.record_intake_failure(HistoryIdentity.from_job(receipt), retry=False, result="invalid_command")
        return message(str(error))
    callback_job = {"id": receipt["id"], "application_id": config.application_id, "token": token}
    validation_error = None
    try:
        job = dependencies.prepare(interaction, config)
        initial = {"type": 5, "data": {"flags": 0 if job["action"]["sub_command"] == "draw" else 64}}
    except InvalidCommand as error:
        job = receipt
        validation_error = str(error)
        initial = message(validation_error)

    # This path uses only the standard library; no Bot Token or AWS SDK is needed.
    responder = dependencies.responder
    try:
        newly_acknowledged = responder.acknowledge(callback_job, initial)
    except Exception as error:
        _log_failure(receipt["id"], "callback", error)
        raise
    LOGGER.info("gatcha intake job=%s stage=acknowledged duration_ms=%.3f",
                receipt["id"], (time.perf_counter() - started) * 1000)

    history = None
    enqueue_attempted = False
    try:
        history = dependencies.history()
        identity = HistoryIdentity.from_job(job)
        history.receive(identity)
        if validation_error is not None:
            history.record_intake_failure(identity, retry=False, result="invalid_command")
            return None
        enqueue_attempted = True
        dependencies.queue.enqueue(job)
        LOGGER.info("gatcha intake job=%s stage=queued duration_ms=%.3f",
                    receipt["id"], (time.perf_counter() - started) * 1000)
    except Exception as error:
        _log_failure(receipt["id"], "enqueue" if enqueue_attempted else "receipt", error)
        notify = newly_acknowledged and validation_error is None
        if history is not None:
            try:
                applied = history.record_intake_failure(HistoryIdentity.from_job(job),
                    retry=enqueue_attempted, result="intake_failure")
                # A worker may already have completed an ambiguously accepted send.
                notify = notify and applied
            except Exception as history_error:
                _log_failure(receipt["id"], "record_failure", history_error)
        if notify:
            text = ("受付結果を確認できません。処理が続く可能性があります。しばらくお待ちください。"
                    if enqueue_attempted else "受付処理に失敗しました。時間をおいて再実行してください。")
            try:
                responder.reply(callback_job, {"content": text, "allowed_mentions": {"parse": []}}, timeout=2)
            except Exception as reply_error:
                _log_failure(receipt["id"], "error_reply", reply_error)
    # The initial callback has already been sent, including when later work fails.
    return None
