from botocore.exceptions import ClientError

from ..valueobjects.history_status import HistoryStatus
from .dynamo_repository import conditional
from .job_history_repository import JobHistoryRepository
from .item_converters import slash_commands_history
from ..valueobjects.slash_commands_history import SlashCommandsHistory


class SlashCommandsHistoryRepository(JobHistoryRepository[SlashCommandsHistory]):
    _data = staticmethod(slash_commands_history)

    def _partition(self, job):
        if job["action"] == {"command": "gatcha", "sub_command": "auto"}:
            raise ValueError("Automatic posts are not slash commands")
        return f"SLASH_COMMANDS_HISTORY|{job['guild_id']}"

    def _metadata(self, job):
        metadata = super()._metadata(job)
        for name, attribute in (("guild", "target_guild_id"), ("channel", "target_channel_id"),
                                ("message_id", "target_message_id"), ("slots", "target_slots")):
            if name in job.get("args", {}):
                metadata[attribute] = job["args"][name]
        return metadata

    def receive(self, job):
        """Persist receipt once without resetting a retried interaction's state."""
        try:
            self._table.put_item(Item={**self._key(job), **self._metadata(job),
                                       "status": HistoryStatus.QUEUED.value},
                                 ConditionExpression="attribute_not_exists(PK)")
        except ClientError as error:
            if not conditional(error):
                raise

    def update_pending(self, job, *, status, **values) -> bool:
        """Record a result without regressing an already completed command."""
        if status == HistoryStatus.SUCCESS:
            values.setdefault("result", "completed")
        update = self._update_request(job, status=status, **values)
        update["ExpressionAttributeNames"]["#s"] = "status"
        protected = [state for state in HistoryStatus if state.is_terminal]
        if status != HistoryStatus.SUCCESS:
            protected.append(HistoryStatus.DELIVERED)
        conditions = []
        for index, state in enumerate(protected):
            key = f":protected{index}"
            update["ExpressionAttributeValues"][key] = state.value
            conditions.append(f"#s <> {key}")
        try:
            self._table.update_item(**update,
                ConditionExpression="attribute_not_exists(PK) OR (" + " AND ".join(conditions) + ")")
            return True
        except ClientError as error:
            if not conditional(error):
                raise
            return False
