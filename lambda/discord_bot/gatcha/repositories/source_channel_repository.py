from .dynamo_repository import DynamoRepository


class SourceChannelRepository(DynamoRepository):
    def find_by_id(self, guild_id, channel_id):
        return self._get(f"SOURCES|{guild_id}", channel_id)

    def list_active(self, guild_id):
        return [item for item in self._query(f"SOURCES|{guild_id}") if item.get("active")]

    def save(self, guild_id, channel_id, *, active, revision):
        return self._save_revision(f"SOURCES|{guild_id}", channel_id, revision,
                                   channel_id=channel_id, active=active)
