"""仮応答を先に返し、受付履歴の保存とジョブ投入を行う。"""
from collections.abc import Callable
import logging
import time

from application.support.diagnostics import emit, elapsed_ms, job_fields, log_context, logger, set_context

from application.dto.command_intake_dto import CommandIntakeInput, CommandIntakeOutput, ReplyTarget
from ports.command_history import CommandHistory
from ports.interaction_responder import InteractionResponder
from ports.job_queue import JobQueue

LOGGER = logger(__name__)


class CommandIntakeUseCase:
    def __init__(self, *, history: Callable[[], CommandHistory], queue: JobQueue,
                 responder: InteractionResponder):
        self.history = history
        self.queue = queue
        self.responder = responder

    def execute(self, request: CommandIntakeInput) -> CommandIntakeOutput:
        with log_context(**job_fields(request.message)):
            return self._execute(request)

    def _execute(self, request: CommandIntakeInput) -> CommandIntakeOutput:
        job = request.message
        identity = request.identity
        target: ReplyTarget = {name: job[name] for name in ("id", "application_id", "token")}
        # 履歴ファクトリーを解決する前に初回応答を完了する。
        started = time.perf_counter()
        set_context(stage="callback")
        try:
            newly_acknowledged = self.responder.acknowledge(target, {
                "type": 5,
                "data": {"flags": 64},
            })
        except Exception as error:
            emit(LOGGER, logging.ERROR, "intake_failed", error=error, reason_code="callback_failed",
                 duration_ms=elapsed_ms(started))
            raise
        set_context(stage="acknowledged")
        emit(LOGGER, logging.INFO, "intake_stage_completed", newly_acknowledged=newly_acknowledged,
             duration_ms=elapsed_ms(started))
        history = None
        enqueue_attempted = False
        try:
            set_context(stage="receipt")
            history = self.history()
            history.receive(identity)
            set_context(stage="receipt_saved")
            emit(LOGGER, logging.INFO, "intake_stage_completed", duration_ms=elapsed_ms(started))
            enqueue_attempted = True
            set_context(stage="enqueue")
            self.queue.enqueue(job)
            set_context(stage="queued")
            emit(LOGGER, logging.INFO, "intake_stage_completed", intake_status="queued", duration_ms=elapsed_ms(started))
        except Exception as error:
            self._log_failure(job["id"], "enqueue" if enqueue_attempted else "receipt", error)
            notify = newly_acknowledged
            if history is not None:
                try:
                    applied = history.record_intake_failure(identity, retry=enqueue_attempted,
                                                            result="intake_failure")
                    notify = notify and applied
                except Exception as history_error:
                    self._log_failure(job["id"], "record_failure", history_error)
            if notify:
                text = ("受付結果を確認できません。処理が続く可能性があります。しばらくお待ちください。"
                        if enqueue_attempted else "受付処理に失敗しました。時間をおいて再実行してください。")
                try:
                    self.responder.reply(target, {
                        "content": text,
                        "allowed_mentions": {"parse": []},
                    }, timeout=2)
                except Exception as reply_error:
                    self._log_failure(job["id"], "error_reply", reply_error)
            return CommandIntakeOutput(job["id"], "enqueue_unknown" if enqueue_attempted else "receipt_failed",
                                      newly_acknowledged)
        return CommandIntakeOutput(job["id"], "queued", newly_acknowledged)

    @staticmethod
    def _log_failure(job_id, stage, error):
        # 例外本文・ジョブ本文・返信資格情報をログに含めない。
        emit(LOGGER, logging.ERROR, "intake_failed", error=error, job_id=job_id, stage=stage,
             reason_code={"enqueue": "enqueue_unknown", "receipt": "receipt_failed",
                          "record_failure": "record_failure", "error_reply": "error_reply_failed"}[stage])
