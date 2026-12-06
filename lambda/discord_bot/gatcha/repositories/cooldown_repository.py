from botocore.exceptions import ClientError

from .dynamo_repository import DynamoRepository, conditional


class CooldownRepository(DynamoRepository[None]):
    def try_acquire(self, guild_id, job_id, now) -> bool:
        try:
            self._table.update_item(Key={"PK": f"COOLDOWN#{guild_id}", "SK": "MANUAL"},
                                    UpdateExpression="SET nextAt = :next, jobId = :job",
                                    ConditionExpression="attribute_not_exists(PK) OR nextAt <= :now OR jobId = :job",
                                    ExpressionAttributeValues={":next": now + 30, ":now": now, ":job": job_id})
            return True
        except ClientError as error:
            if conditional(error):
                return False
            raise
