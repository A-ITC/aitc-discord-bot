"""Tests for scripts/prepare-command-migration.py."""

import copy
import unittest
from tests.support.paths import ROOT
from tests.support.command_migration import migration


class CommandMigrationTests(unittest.TestCase):
    def test_worker_first_changes_only_worker_code_and_handler(self):
        current = migration.load_template(ROOT / "template.yaml")
        original = copy.deepcopy(current)
        result = migration.migration_template(
            current, mode="worker-first", bucket="new-bucket", key="new.zip"
        )
        self.assertEqual(current, original)
        worker = result["Resources"]["GatchaWorkerFunction"]["Properties"]
        self.assertEqual(worker["Code"], {"S3Bucket": "new-bucket", "S3Key": "new.zip"})
        worker["Code"] = original["Resources"]["GatchaWorkerFunction"]["Properties"][
            "Code"
        ]
        worker["Handler"] = original["Resources"]["GatchaWorkerFunction"]["Properties"][
            "Handler"
        ]
        self.assertEqual(result, original)

    def test_rollback_restores_only_intake_code_and_handler_and_freezes_old_zip(self):
        current = migration.load_template(ROOT / "template.yaml")
        previous = copy.deepcopy(current)
        previous["Resources"]["InteractionsFunction"]["Properties"]["Handler"] = (
            "interactions_handler.lambda_handler"
        )
        result = migration.migration_template(
            current,
            mode="rollback-intake",
            bucket="old-bucket",
            key="old.zip",
            previous=previous,
        )
        intake = result["Resources"]["InteractionsFunction"]["Properties"]
        self.assertEqual(intake["Handler"], "interactions_handler.lambda_handler")
        self.assertEqual(intake["Code"], {"S3Bucket": "old-bucket", "S3Key": "old.zip"})
        self.assertEqual(
            result["Resources"]["GatchaWorkerFunction"],
            current["Resources"]["GatchaWorkerFunction"],
        )
        self.assertEqual(
            intake["FunctionName"],
            current["Resources"]["InteractionsFunction"]["Properties"]["FunctionName"],
        )
        intake["Handler"] = current["Resources"]["InteractionsFunction"]["Properties"][
            "Handler"
        ]
        intake["Code"] = current["Resources"]["InteractionsFunction"]["Properties"][
            "Code"
        ]
        self.assertEqual(result, current)

    def test_function_names_connections_and_logs_use_new_roles_with_existing_logical_ids(
        self,
    ):
        resources = migration.load_template(ROOT / "template.yaml")["Resources"]
        for logical_id, suffix, log_id in [
            ("InteractionsFunction", "command-intake", "FunctionLogGroup"),
            ("GatchaWorkerFunction", "command-worker", "WorkerLogGroup"),
        ]:
            function = resources[logical_id]["Properties"]
            self.assertEqual(
                function["FunctionName"], {"Fn::Sub": "${AWS::StackName}-" + suffix}
            )
            log = resources[log_id]
            self.assertEqual(log["DeletionPolicy"], "Retain")
            self.assertEqual(log["UpdateReplacePolicy"], "Retain")
            self.assertEqual(
                log["Properties"]["LogGroupName"],
                {"Fn::Sub": "/aws/lambda/${AWS::StackName}-" + suffix},
            )
        self.assertEqual(
            resources["Integration"]["Properties"]["IntegrationUri"],
            {"Fn::GetAtt": ["InteractionsFunction", "Arn"]},
        )
        self.assertEqual(
            resources["InvokePermission"]["Properties"]["FunctionName"],
            {"Ref": "InteractionsFunction"},
        )
        self.assertEqual(
            resources["GatchaQueueConsumer"]["Properties"]["FunctionName"],
            {"Ref": "GatchaWorkerFunction"},
        )
