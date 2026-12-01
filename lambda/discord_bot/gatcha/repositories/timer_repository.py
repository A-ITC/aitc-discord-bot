from .dynamo_repository import DynamoRepository


class TimerRepository(DynamoRepository):
    def find_by_guild(self, guild_id):
        return self._get("TIMERS", f"GUILD#{guild_id}")

    def list_active(self):
        return [item for item in self._query("TIMERS") if item.get("active", True)]

    def save(self, guild_id, *, channel_id, source_guild_id, slots, revision):
        return self._save_revision("TIMERS", f"GUILD#{guild_id}", revision, guild_id=guild_id,
                                   channel_id=channel_id, source_guild_id=source_guild_id,
                                   slots=slots, version=revision, active=True)

    def stop(self, guild_id, *, revision):
        # A tombstone prevents an older queued configuration from recreating a timer.
        return self._save_revision("TIMERS", f"GUILD#{guild_id}", revision,
                                   guild_id=guild_id, active=False, version=revision)
