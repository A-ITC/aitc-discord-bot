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
        acknowledgement = {"type": 5}
        if not request.public_reply:
            acknowledgement["data"] = {"flags": 64}
        newly_acknowledged = self.responder.acknowledge(target, acknowledgement)
        history = None
        enqueue_attempted = False
        try:
            history = self.history()
            history.receive(identity)
            enqueue_attempted = True
            self.queue.enqueue(job)
        except Exception:
            status = "enqueue_unknown" if enqueue_attempted else "receipt_failed"
            LOGGER.exception("Command enqueue failed" if enqueue_attempted else "Command receipt could not be saved",
                             extra={"intake_status": status})
            notify = newly_acknowledged
            if history is not None:
                try:
                    applied = history.record_intake_failure(identity, retry=enqueue_attempted,
                                                            result="intake_failure")
                    notify = notify and applied
                except Exception:
                    LOGGER.exception("Command intake failure could not be saved")
            if notify:
                text = ("受付結果を確認できません。処理が続く可能性があります。しばらくお待ちください。"
                        if enqueue_attempted else "受付処理に失敗しました。時間をおいて再実行してください。")
                try:
                    self.responder.reply(target, {
                        "content": text,
                        "allowed_mentions": {"parse": []},
                    }, timeout=2)
                except Exception:
                    LOGGER.exception("Command intake error notification failed")
            return CommandIntakeOutput(job["id"], status, newly_acknowledged)
        LOGGER.info("Command intake completed", extra={"intake_status": "queued"})
        return CommandIntakeOutput(job["id"], "queued", newly_acknowledged)
