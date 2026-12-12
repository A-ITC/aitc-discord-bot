"""ジョブ投入の契約。JSON化・キューURL・配信遅延は実装側の設定。"""
from typing import Protocol

from application.dto.command_worker_dto import WorkerJob


class JobQueue(Protocol):
    def enqueue(self, job: WorkerJob) -> None: ...
