"""コマンド選択・実行状態・配信・通知の協力オブジェクトの契約。"""
from typing import Protocol

from application.dto.command_execution_dto import CommandContext, ExecutionPlan, ExecutionJob, ScheduledMessage
from ports.execution import DeliveryExecution, NotificationExecution


class CommandDispatcher(Protocol):
    def execute(self, context: CommandContext) -> ExecutionPlan: ...


class WorkDelivery(Protocol):
    def deliver(self, job: ExecutionJob | ScheduledMessage, execution: DeliveryExecution) -> None: ...


class ResultNotifier(Protocol):
    def send(self, job: ExecutionJob | ScheduledMessage, execution: NotificationExecution) -> None: ...
