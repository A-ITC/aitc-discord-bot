"""Bind a manual draw's reply credentials outside the domain strategy."""

from dataclasses import dataclass, field

from application.dto.reply_target import ReplyTarget
from ports.command_worker import WorkDelivery
from ports.execution import DeliveryExecution


@dataclass(frozen=True)
class ReplyDelivery:
    delivery: WorkDelivery
    target: ReplyTarget = field(repr=False)

    def deliver(self, job: dict, execution: DeliveryExecution) -> None:
        self.delivery.deliver({**job, **self.target}, execution)
