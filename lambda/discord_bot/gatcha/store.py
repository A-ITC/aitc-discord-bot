"""DynamoDB state. Tokens and message bodies are never stored here."""
from botocore.exceptions import ClientError

from .domain import history_key, job_metadata
from .errors import Retryable


def conditional(error):
    return isinstance(error, ClientError) and error.response["Error"]["Code"] == "ConditionalCheckFailedException"


class Store:
    def __init__(self, table):
        self.table = table

    def get(self, pk, sk):
        return self.table.get_item(Key={"PK": pk, "SK": sk}, ConsistentRead=True).get("Item")

    def get_job(self, job):
        key = history_key(job)
        return self.get(key["PK"], key["SK"])

    def query(self, pk, *, latest=None, status=None, prefix=None):
        kwargs = {"KeyConditionExpression": "PK = :pk", "ExpressionAttributeValues": {":pk": pk}, "ConsistentRead": True}
        if prefix is not None:
            kwargs["KeyConditionExpression"] += " AND begins_with(SK, :prefix)"
            kwargs["ExpressionAttributeValues"][":prefix"] = prefix
        if status is not None:
            kwargs.update(FilterExpression="#status = :status", ExpressionAttributeNames={"#status": "status"})
            kwargs["ExpressionAttributeValues"][":status"] = status
        if latest is not None:
            kwargs.update(ScanIndexForward=False, Limit=latest)
        result = []
        while True:
            page = self.table.query(**kwargs)
            result.extend(page.get("Items", []))
            if latest is not None and len(result) >= latest:
                return result[:latest]
            if not page.get("LastEvaluatedKey"):
                return result
            kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
            if latest is not None:
                # Limit counts evaluated items, including failures filtered out above.
                kwargs["Limit"] = latest - len(result)

    def put(self, pk, sk, **values):
        self.table.put_item(Item={"PK": pk, "SK": sk, **values})

    def put_revision(self, pk, sk, revision, **values):
        revision = str(revision).zfill(20)
        try:
            self.table.put_item(Item={"PK": pk, "SK": sk, **values, "revision": revision},
                                ConditionExpression="attribute_not_exists(#revision) OR #revision <= :revision",
                                ExpressionAttributeNames={"#revision": "revision"},
                                ExpressionAttributeValues={":revision": revision})
            return True
        except ClientError as error:
            if conditional(error):
                return False
            raise

    def disable_work(self, pk, sk):
        try:
            self.table.update_item(Key={"PK": pk, "SK": sk}, UpdateExpression="SET #active = :inactive",
                                   ConditionExpression="attribute_exists(PK)",
                                   ExpressionAttributeNames={"#active": "active"},
                                   ExpressionAttributeValues={":inactive": False})
        except ClientError as error:
            if not conditional(error):
                raise

    def _job_update(self, job, **values):
        values = {**job_metadata(job), **values}
        names = {f"#k{i}": key for i, key in enumerate(values)}
        expression_values = {f":v{i}": value for i, value in enumerate(values.values())}
        return dict(Key=history_key(job),
                    UpdateExpression="SET " + ", ".join(f"#k{i} = :v{i}" for i in range(len(values))),
                    ExpressionAttributeNames=names, ExpressionAttributeValues=expression_values)

    def update_job(self, job, **values):
        self.table.update_item(**self._job_update(job, **values))

    def claim(self, job, now):
        try:
            update = self._job_update(job, status="RUNNING", leaseUntil=now + 80)
            update["ExpressionAttributeNames"]["#s"] = "status"
            update["ExpressionAttributeValues"].update({":running": "RUNNING", ":retry": "RETRY", ":now": now})
            response = self.table.update_item(**update,
                ConditionExpression="attribute_not_exists(PK) OR #s = :retry OR (#s = :running AND leaseUntil < :now)",
                ReturnValues="ALL_NEW")
            return response["Attributes"]
        except ClientError as error:
            if not conditional(error):
                raise
            return None

    def lock(self, guild, source_guild, mode, job_id, now):
        try:
            self.table.put_item(Item={"PK": f"LOCK|{guild}|{source_guild}|{mode}", "SK": "STATE", "owner": job_id, "until": now + 80},
                                ConditionExpression="attribute_not_exists(PK) OR #until < :now",
                                ExpressionAttributeNames={"#until": "until"}, ExpressionAttributeValues={":now": now})
        except ClientError as error:
            if conditional(error):
                raise Retryable("guild_busy") from None
            raise

    def unlock(self, guild, source_guild, mode, job_id):
        try:
            self.table.delete_item(Key={"PK": f"LOCK|{guild}|{source_guild}|{mode}", "SK": "STATE"},
                                   ConditionExpression="#owner = :owner", ExpressionAttributeNames={"#owner": "owner"},
                                   ExpressionAttributeValues={":owner": job_id})
        except ClientError as error:
            if not conditional(error):
                raise

    def cooldown(self, guild, job_id, now):
        try:
            self.table.update_item(Key={"PK": f"COOLDOWN#{guild}", "SK": "MANUAL"},
                                   UpdateExpression="SET nextAt = :next, jobId = :job",
                                   ConditionExpression="attribute_not_exists(PK) OR nextAt <= :now OR jobId = :job",
                                   ExpressionAttributeValues={":next": now + 30, ":now": now, ":job": job_id})
            return True
        except ClientError as error:
            if conditional(error):
                return False
            raise

    def complete_delivery(self, job):
        # State and delivery metadata now share one item; a single update is atomic.
        self.table.update_item(Key=history_key(job), UpdateExpression="SET #s = :done",
                               ConditionExpression="#s = :delivered OR #s = :done",
                               ExpressionAttributeNames={"#s": "status"},
                               ExpressionAttributeValues={":done": "SUCCESS", ":delivered": "DELIVERED"})
