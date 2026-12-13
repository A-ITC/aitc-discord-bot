"""Delivery receives business metadata, never reply credentials."""
from typing import Protocol
from ports.execution import DeliveryExecution

class WorkDelivery(Protocol):
    def deliver(self, job: dict, execution: DeliveryExecution) -> None: ...
