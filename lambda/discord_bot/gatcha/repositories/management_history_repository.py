from .job_history_repository import JobHistoryRepository


class ManagementHistoryRepository(JobHistoryRepository):
    def _partition(self, job):
        if job["action"] in ("draw", "auto"):
            raise ValueError("Expected a management job")
        return f"MANAGEMENT_HISTORY|{job['guild_id']}"

    def _metadata(self, job):
        metadata = super()._metadata(job)
        for name, attribute in (("guild", "target_guild_id"), ("channel", "target_channel_id"),
                                ("message_id", "target_message_id"), ("slots", "target_slots")):
            if name in job["args"]:
                metadata[attribute] = job["args"][name]
        return metadata
