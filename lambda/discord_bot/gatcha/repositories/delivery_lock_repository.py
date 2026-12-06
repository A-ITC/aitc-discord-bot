from botocore.exceptions import ClientError

from ..errors import Retryable
from .dynamo_repository import DynamoRepository, conditional


class DeliveryLockRepository(DynamoRepository[None]):
    def acquire(self, guild_id, source_guild_id, mode, job_id, now):
        try:
            self._table.put_item(
                Item={"PK": f"LOCK|{guild_id}|{source_guild_id}|{mode}", "SK": "STATE", "owner": job_id, "until": now + 80},
                ConditionExpression="attribute_not_exists(PK) OR #until < :now",
                ExpressionAttributeNames={"#until": "until"}, ExpressionAttributeValues={":now": now})
        except ClientError as error:
            if conditional(error):
                raise Retryable("guild_busy") from None
            raise

    def release(self, guild_id, source_guild_id, mode, job_id):
        try:
            self._table.delete_item(Key={"PK": f"LOCK|{guild_id}|{source_guild_id}|{mode}", "SK": "STATE"},
                                    ConditionExpression="#owner = :owner", ExpressionAttributeNames={"#owner": "owner"},
                                    ExpressionAttributeValues={":owner": job_id})
        except ClientError as error:
            if not conditional(error):
                raise
