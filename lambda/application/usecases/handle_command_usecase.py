"""Acknowledge, persist and execute a command in the current invocation."""
import logging
import time

from application.dto.handle_command_dto import HandleCommandInput, HandleCommandOutput
from application.support.time_budget import TimeBudget
from domain.errors import Retryable

LOGGER = logging.getLogger(__name__)


class HandleCommandUseCase:
    def __init__(self, *, history, execution, responder, remaining_millis=None,
                 budget_factory=TimeBudget, sleep=time.sleep):
        self.history = history
        self.execution = execution
        self.responder = responder
        self.remaining_millis = remaining_millis
        self.budget_factory = budget_factory
        self.sleep = sleep

    def execute(self, request: HandleCommandInput) -> HandleCommandOutput:
        job = request.message
        target = {name: job[name] for name in ("id", "application_id", "token")}
        acknowledgement = {"type": 5}
        if not request.public_reply:
            acknowledgement["data"] = {"flags": 64}
        # Resolve infrastructure only after the initial acknowledgement.
        newly_acknowledged = self.responder.acknowledge(target, acknowledgement)
        history = None
        try:
            history = self.history()
            history.receive(request.identity)
        except Exception as error:
            LOGGER.error("Command receipt could not be saved", extra={
                "intake_status": "receipt_failed", "exception_type": type(error).__name__})
            notify = newly_acknowledged
            if history is not None:
                try:
                    notify = history.record_intake_failure(request.identity, retry=False,
                        result="intake_failure") and notify
                except Exception:
                    notify = False
                    LOGGER.error("Command intake failure could not be saved")
            if notify:
                try:
                    self.responder.reply(target, {
                        "content": "受付処理に失敗しました。時間をおいて再実行してください。",
                        "allowed_mentions": {"parse": []},
                    }, timeout=2)
                except Exception:
                    LOGGER.error("Command intake error notification failed")
            return HandleCommandOutput(job["id"], "receipt_failed", newly_acknowledged)

        try:
            service = self.execution()
            budget = self.budget_factory(seconds=15, remaining_millis=self.remaining_millis)
            for attempt in range(3):
                try:
                    with budget.activate():
                        service.execute(request.command, retry_unexpected=False)
                    return HandleCommandOutput(job["id"], "completed", newly_acknowledged)
                except Retryable as error:
                    LOGGER.warning("Command execution needs a retry", extra={
                        "interaction_id": job["id"], "attempt": attempt + 1})
                    delay = max(0.25 * (2 ** attempt), error.retry_after or 0)
                    if error.retry_after is not None:
                        if attempt == 2 or budget.deadline - budget.clock() < delay + 0.1:
                            LOGGER.error("Rate limit exceeds local retry window; manual recovery is required",
                                         extra={"interaction_id": job["id"]})
                            return HandleCommandOutput(job["id"], "incomplete", newly_acknowledged)
                    if attempt == 2 or budget.timeout(delay + 0.1) < delay + 0.1:
                        break
                    self.sleep(delay)
        except Retryable:
            pass
        except Exception as error:
            # Storage/operation outcomes may be unknown; never blindly repeat them.
            LOGGER.error("Command execution requires manual review", extra={
                "interaction_id": job["id"], "exception_type": type(error).__name__})
            return HandleCommandOutput(job["id"], "incomplete", newly_acknowledged)

        try:
            # Preserve active/terminal states; NOTIFYING resumes only its saved result.
            with self.budget_factory(seconds=5, remaining_millis=self.remaining_millis,
                                     reserve_seconds=2).activate():
                service.execute(request.command, exhausted=True, retry_unexpected=False)
            return HandleCommandOutput(job["id"], "completed", newly_acknowledged)
        except Exception as error:
            LOGGER.error("Command remains incomplete; manual recovery is required", extra={
                "interaction_id": job["id"], "exception_type": type(error).__name__})
            return HandleCommandOutput(job["id"], "incomplete", newly_acknowledged)
