"""Delivery receives business metadata, never reply credentials."""
from typing import Protocol

class WorkDelivery(Protocol):
    def deliver(self, job: dict, execution) -> None: ...
