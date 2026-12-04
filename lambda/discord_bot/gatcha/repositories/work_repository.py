from botocore.exceptions import ClientError

from .dynamo_repository import DynamoRepository, conditional


class WorkRepository(DynamoRepository):
    def find_by_id(self, guild_id, channel_id, message_id):
        return self._get(f"WORKS|{guild_id}", f"{channel_id}|{message_id}")

    def list_by_channel(self, guild_id, channel_id):
        return self._query(f"WORKS|{guild_id}", prefix=f"{channel_id}|")

    def save(self, guild_id, channel_id, message_id, *, active, revision):
        return self._save_revision(f"WORKS|{guild_id}", f"{channel_id}|{message_id}", revision,
                                   message_id=message_id, channel_id=channel_id, active=active)

    def disable(self, guild_id, channel_id, message_id):
        """Retain deleted Discord works without changing the management revision."""
        try:
            self._table.update_item(Key={"PK": f"WORKS|{guild_id}", "SK": f"{channel_id}|{message_id}"},
                                    UpdateExpression="SET #active = :inactive", ConditionExpression="attribute_exists(PK)",
                                    ExpressionAttributeNames={"#active": "active"},
                                    ExpressionAttributeValues={":inactive": False})
        except ClientError as error:
            if not conditional(error):
                raise
