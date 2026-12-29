"""In-memory DynamoDB subset used to exercise real repositories without AWS."""

import copy
from botocore.exceptions import ClientError


class MemoryTable:
    """Repositoryのテストに使う、メモリー上のDynamoDB代替実装。
    必要な取得・Query・保存・条件付き更新と競合を再現する。
    AWSへ接続せず、返すデータをコピーしてテスト間の意図しない共有を防ぐ。"""

    def __init__(self):
        self.items = {}

    def put(self, pk, sk, **values):
        self.items[pk, sk] = copy.deepcopy(dict(PK=pk, SK=sk, **values))

    def get(self, pk, sk):
        return copy.deepcopy(self.items.get((pk, sk)))

    def query_items(self, pk, *, latest=None, status=None, prefix=None):
        values = [
            copy.deepcopy(value)
            for (key, sk), value in self.items.items()
            if key == pk
            and (status is None or value.get("status") == status)
            and (prefix is None or sk.startswith(prefix))
        ]
        values.sort(key=lambda value: value["SK"], reverse=latest is not None)
        return values[:latest] if latest is not None else values

    def get_job(self, job):
        action = job["action"]["sub_command"]
        if job["action"]["command"] == "gatcha" and action in ("draw", "auto"):
            mode = "AUTO" if action == "auto" else "MANUAL"
            pk = f"GATCHA_HISTORY|{job['guild_id']}|{job['source_guild_id']}|{mode}"
        else:
            pk = f"SLASH_COMMANDS_HISTORY|{job['guild_id']}"
        return self.get(pk, f"{job['timestamp']:016d}|{job['id']}")

    def update_job(self, job, **values):
        from adapters.outbound.dynamodb import GatchaRepositories

        GatchaRepositories(table=self).history_for(job).update(job, **values)

    @staticmethod
    def _conflict(operation):
        raise ClientError(
            {"Error": {"Code": "ConditionalCheckFailedException"}}, operation
        )

    def get_item(self, *, Key, ConsistentRead):
        assert ConsistentRead
        item = self.get(Key["PK"], Key["SK"])
        return {"Item": item} if item is not None else {}

    def query(self, **kwargs):
        assert kwargs["ConsistentRead"]
        expression_values = kwargs["ExpressionAttributeValues"]
        descending = not kwargs.get("ScanIndexForward", True)
        values = self.query_items(
            expression_values[":pk"], prefix=expression_values.get(":prefix")
        )
        values.sort(key=lambda value: value["SK"], reverse=descending)
        if "ExclusiveStartKey" in kwargs:
            start = kwargs["ExclusiveStartKey"]["SK"]
            values = [
                value
                for value in values
                if (value["SK"] < start if descending else value["SK"] > start)
            ]
        evaluated = values[: kwargs["Limit"]] if "Limit" in kwargs else values
        result = {
            "Items": [
                value
                for value in evaluated
                if ":status" not in expression_values
                or value.get("status") == expression_values[":status"]
            ]
        }
        if len(evaluated) < len(values):
            result["LastEvaluatedKey"] = {
                name: evaluated[-1][name] for name in ("PK", "SK")
            }
        return result

    def put_item(
        self,
        *,
        Item,
        ConditionExpression=None,
        ExpressionAttributeValues=None,
        **kwargs,
    ):
        old = self.get(Item["PK"], Item["SK"])
        if ConditionExpression is None:
            pass
        elif "#revision" in ConditionExpression:
            if (
                old is not None
                and old.get("revision", "") > ExpressionAttributeValues[":revision"]
            ):
                self._conflict("PutItem")
        elif "#until" in ConditionExpression:
            if old is not None and old["until"] >= ExpressionAttributeValues[":now"]:
                self._conflict("PutItem")
        elif ConditionExpression == "attribute_not_exists(PK)":
            if old is not None:
                self._conflict("PutItem")
        else:
            raise AssertionError(f"Unsupported Put condition: {ConditionExpression}")
        self.items[Item["PK"], Item["SK"]] = copy.deepcopy(Item)
        return {}

    def update_item(
        self,
        *,
        Key,
        UpdateExpression,
        ExpressionAttributeValues,
        ExpressionAttributeNames=None,
        ConditionExpression=None,
        ReturnValues=None,
    ):
        values, names = ExpressionAttributeValues, ExpressionAttributeNames or {}
        old = self.get(Key["PK"], Key["SK"])
        if ConditionExpression is not None:
            if ":from0" in values:
                allowed = old is not None and old.get("status") in {
                    value for name, value in values.items() if name.startswith(":from")
                }
            elif ":retry" in values:
                allowed = (
                    old is None
                    or old.get("status") in (values[":retry"], values[":queued"])
                    or (
                        old.get("status") == values[":running"]
                        and old["leaseUntil"] < values[":now"]
                    )
                )
            elif ":protected0" in values:
                protected = {
                    value
                    for name, value in values.items()
                    if name.startswith(":protected")
                }
                allowed = old is None or old.get("status") not in protected
            elif ":delivered" in values:
                allowed = old is not None and old.get("status") in (
                    values[":delivered"],
                    values[":done"],
                )
            elif ConditionExpression == "attribute_exists(PK)":
                allowed = old is not None
            else:
                raise AssertionError(
                    f"Unsupported Update condition: {ConditionExpression}"
                )
            if not allowed:
                self._conflict("UpdateItem")
        assert UpdateExpression.startswith("SET ")
        item = old if old is not None else dict(Key)
        for assignment in UpdateExpression[4:].split(", "):
            name, value = assignment.split(" = ")
            item[names.get(name, name)] = copy.deepcopy(values[value])
        self.items[Key["PK"], Key["SK"]] = item
        return {"Attributes": copy.deepcopy(item)} if ReturnValues == "ALL_NEW" else {}

    def delete_item(
        self, *, Key, ConditionExpression=None, ExpressionAttributeValues=None, **kwargs
    ):
        if ConditionExpression is not None:
            assert ConditionExpression == "#owner = :owner"
            old = self.get(Key["PK"], Key["SK"])
            if old is None or old.get("owner") != ExpressionAttributeValues[":owner"]:
                self._conflict("DeleteItem")
        self.items.pop((Key["PK"], Key["SK"]), None)
        return {}
