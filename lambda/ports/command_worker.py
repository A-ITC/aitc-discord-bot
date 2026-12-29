"""コマンド選択・実行状態・配信・通知の協力オブジェクトの契約。"""

from typing import Protocol

from application.dto.command_execution_dto import (
    CommandContext,
    ExecutionPlan,
    ExecutionJob,
    ScheduledMessageBody,
)
from ports.execution import DeliveryExecution, NotificationExecution


class CommandDispatcher(Protocol):
    """コマンドに応じた処理を選択し、実行計画を作成する。"""

    def execute(self, context: CommandContext) -> ExecutionPlan:
        """コマンドを検証し、実行する操作と配信の要否を含む計画を返す。"""
        ...

    def scheduled_post(self, job: ScheduledMessageBody) -> ExecutionPlan:
        """お知らせの定時ジョブを共通コマンドの実行計画へ変換する。"""
        ...


class WorkDelivery(Protocol):
    """ワーカーから手動抽選と自動投稿の作品配信を受け付ける。"""

    def deliver(
        self, job: ExecutionJob | ScheduledMessageBody, execution: DeliveryExecution
    ) -> None:
        """手動抽選または自動投稿で選んだ作品を配信する。"""
        ...


class ResultNotifier(Protocol):
    """コマンドの実行結果を利用者へ通知する。"""

    def send(
        self, job: ExecutionJob | ScheduledMessageBody, execution: NotificationExecution
    ) -> None:
        """保存済みのコマンド実行結果を元の返信先へ通知する。"""
        ...
