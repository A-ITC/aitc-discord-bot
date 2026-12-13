"""仮応答を先に返し、受付履歴の保存とジョブ投入を行う。"""
from collections.abc import Callable
import logging

from application.dto.command_intake_dto import CommandIntakeInput, CommandIntakeOutput, ReplyTarget
from ports.command_history import CommandHistory
from ports.interaction_responder import InteractionResponder
from ports.job_queue import JobQueue

LOGGER = logging.getLogger(__name__)


class CommandIntakeUseCase:
    def __init__(self, *, history: Callable[[], CommandHistory], queue: JobQueue,
                 responder: InteractionResponder):
        self.history = history
        self.queue = queue
        self.responder = responder

    def execute(self, request: CommandIntakeInput) -> CommandIntakeOutput:
        job = request.message
        identity = request.identity
        target: ReplyTarget = {name: job[name] for name in ("id", "application_id", "token")}
        # 履歴ファクトリーを解決する前に初回応答を完了する。
        newly_acknowledged = self.responder.acknowledge(target, {
            "type": 5,
            "data": {"flags": 64},
        })
        history = None
        enqueue_attempted = False
        try:
            history = self.history()
            history.receive(identity)
            enqueue_attempted = True
            self.queue.enqueue(job)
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
        LOGGER.error("intake job=%s stage=%s exception_type=%s", job_id, stage, type(error).__name__)
