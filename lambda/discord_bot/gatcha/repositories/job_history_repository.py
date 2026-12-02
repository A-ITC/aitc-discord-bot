"""Common execution state operations for posting and command histories."""
from botocore.exceptions import ClientError

from ..valueobjects.history_status import HistoryStatus
from .dynamo_repository import DynamoRepository, conditional


class JobHistoryRepository(DynamoRepository):
    _UPDATE_FIELDS = frozenset(("status", "leaseUntil", "result"))

    @staticmethod
    def _data(item):
        data = DynamoRepository._data(item)
        if "status" in data:
            data["status"] = HistoryStatus(data["status"])
        return data

    def _partition(self, job):
        raise NotImplementedError

    def _key(self, job):
        return {"PK": self._partition(job), "SK": f"{int(job['timestamp']):016d}|{job['id']}"}

    def _metadata(self, job):
        # Allowlist only durable fields, never the interaction token or whole job body.
        action = job["action"]
        if (not isinstance(action, dict) or set(action) != {"command", "sub_command"}
                or not isinstance(action["command"], str) or not action["command"]
                or not isinstance(action["sub_command"], str)):
            raise ValueError("Expected a command/sub_command action map")
        metadata = {"job_id": job["id"], "action": action, "timestamp": int(job["timestamp"]),
                    "guild_id": job["guild_id"], "channel_id": job["channel_id"]}
        if "source_guild_id" in job:
            metadata["source_guild_id"] = job["source_guild_id"]
        return metadata

    def find_by_job(self, job):
        key = self._key(job)
        return self._get(key["PK"], key["SK"])

    def _update_request(self, job, **values):
        if values.keys() - self._UPDATE_FIELDS:
            raise ValueError("Unsupported history attributes")
        if "status" in values:
            if not isinstance(values["status"], HistoryStatus):
                raise TypeError("status must be a HistoryStatus")
            values["status"] = values["status"].value
        values = {**self._metadata(job), **values}
        return dict(Key=self._key(job),
                    UpdateExpression="SET " + ", ".join(f"#k{i} = :v{i}" for i in range(len(values))),
                    ExpressionAttributeNames={f"#k{i}": key for i, key in enumerate(values)},
                    ExpressionAttributeValues={f":v{i}": value for i, value in enumerate(values.values())})

    def update(self, job, **values):
        self._table.update_item(**self._update_request(job, **values))

    def claim(self, job, now):
        try:
            update = self._update_request(job, status=HistoryStatus.RUNNING, leaseUntil=now + 80)
            update["ExpressionAttributeNames"]["#s"] = "status"
            update["ExpressionAttributeValues"].update({":running": HistoryStatus.RUNNING.value,
                                                       ":retry": HistoryStatus.RETRY.value,
                                                       ":queued": HistoryStatus.QUEUED.value, ":now": now})
            response = self._table.update_item(**update,
                ConditionExpression="attribute_not_exists(PK) OR #s = :queued OR #s = :retry OR (#s = :running AND leaseUntil < :now)",
                ReturnValues="ALL_NEW")
            return self._data(response["Attributes"])
        except ClientError as error:
            if not conditional(error):
                raise
            return None
