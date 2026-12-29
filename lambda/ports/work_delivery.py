"""Delivery receives business metadata, never reply credentials."""

from typing import Protocol
from ports.execution import DeliveryExecution


class WorkDelivery(Protocol):
    """手動抽選で選んだ作品の配信をドメインから依頼するための契約。"""

    def deliver(self, job: dict, execution: DeliveryExecution) -> None:
        """手動抽選で選んだ作品を指定されたジョブの情報に基づいて配信する。"""
        ...
