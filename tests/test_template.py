"""Tests for template.yaml."""

import ast
import json
from tests.support.paths import ROOT
from tests.support.infrastructure import InfrastructureFixture


class InfrastructureTests(InfrastructureFixture):
    def test_announcements_share_the_scheduler_and_depend_on_channel_configuration(
        self,
    ) -> None:
        """2本のスケジュールのJST時刻、起動先、設定による有効化を確認する。"""
        resources = self.application["Resources"]
        self.assertEqual(
            self.application["Parameters"]["AnnouncementChannelId"]["Default"], ""
        )
        self.assertEqual(
            resources["GatchaSchedulerFunction"]["Properties"]["Environment"][
                "Variables"
            ]["ANNOUNCEMENT_CHANNEL_ID"],
            {
                "Ref": "AnnouncementChannelId",
            },
        )
        for name, cron, kind in (
            ("MonthlyAnnouncementSchedule", "cron(0 0 1 * ? *)", "monthly"),
            ("AnniversaryAnnouncementSchedule", "cron(0 0 9 5 ? *)", "anniversary"),
        ):
            with self.subTest(name=name):
                resource = resources[name]
                schedule = resource["Properties"]
                self.assertEqual(resource["Condition"], "AnnouncementsEnabled")
                self.assertEqual(schedule["ScheduleExpressionTimezone"], "Asia/Tokyo")
                self.assertEqual(schedule["ScheduleExpression"], cron)
                self.assertEqual(
                    schedule["Target"]["Arn"],
                    {
                        "Fn::GetAtt": ["GatchaSchedulerFunction", "Arn"],
                    },
                )
                self.assertEqual(
                    json.loads(schedule["Target"]["Input"])["announcement"], kind
                )

    def test_all_lambdas_use_native_json_logging_at_info_level(self):
        for name, resource in self.application["Resources"].items():
            if resource["Type"] == "AWS::Lambda::Function":
                with self.subTest(function=name):
                    config = resource["Properties"]["LoggingConfig"]
                    self.assertEqual(config["LogFormat"], "JSON")
                    self.assertEqual(config["ApplicationLogLevel"], "INFO")

    def test_lambda_handlers_have_separate_source_modules(self):
        functions = {
            name: resource["Properties"]["Handler"]
            for name, resource in self.application["Resources"].items()
            if resource["Type"] == "AWS::Lambda::Function"
        }
        modules = set()
        for name, handler in functions.items():
            with self.subTest(function=name):
                module, function = handler.rsplit(".", 1)
                self.assertNotIn(module, modules)
                modules.add(module)
                source = ROOT / "lambda" / (module.replace(".", "/") + ".py")
                tree = ast.parse(source.read_text(encoding="utf-8"))
                entry = next(
                    node
                    for node in tree.body
                    if isinstance(node, ast.FunctionDef) and node.name == function
                )
                self.assertEqual(
                    [arg.arg for arg in entry.args.args], ["event", "context"]
                )

    def test_queue_retry_and_visibility_contract_survives_the_split(self):
        queue = self.stateful["Resources"]["GatchaQueue"]["Properties"]
        dead_letter = self.stateful["Resources"]["GatchaDeadLetterQueue"]["Properties"]
        self.assertEqual(queue["VisibilityTimeout"], 90)
        self.assertEqual(queue["MessageRetentionPeriod"], 900)
        self.assertEqual(dead_letter["MessageRetentionPeriod"], 1209600)
        self.assertEqual(
            queue["RedrivePolicy"],
            {
                "deadLetterTargetArn": {"Fn::GetAtt": ["GatchaDeadLetterQueue", "Arn"]},
                "maxReceiveCount": 5,
            },
        )
        self.assertTrue(
            queue["SqsManagedSseEnabled"] and dead_letter["SqsManagedSseEnabled"]
        )
        worker = self.application["Resources"]["GatchaWorkerFunction"]["Properties"]
        self.assertLess(worker["Timeout"], queue["VisibilityTimeout"])

    def test_intake_can_finish_aws_work_after_sending_the_initial_discord_callback(
        self,
    ):
        resources = self.application["Resources"]
        self.assertEqual(resources["InteractionsFunction"]["Properties"]["Timeout"], 25)
        integration_timeout = resources["Integration"]["Properties"]["TimeoutInMillis"]
        self.assertEqual(integration_timeout, 30000)
        self.assertGreater(
            integration_timeout,
            resources["InteractionsFunction"]["Properties"]["Timeout"] * 1000,
        )

    def test_application_uses_the_stateful_output_contract_for_all_references(self):
        parameters = {
            "MasterTableName",
            "MasterTableArn",
            "GatchaTableName",
            "GatchaTableArn",
            "GatchaQueueUrl",
            "GatchaQueueArn",
            "GatchaDeadLetterQueueUrl",
        }
        self.assertTrue(parameters <= self.application["Parameters"].keys())
        self.assertEqual(parameters, self.stateful["Outputs"].keys())
        resources = self.application["Resources"]
        for name in (
            "InteractionsFunction",
            "GatchaWorkerFunction",
            "GatchaSchedulerFunction",
        ):
            with self.subTest(function=name):
                variables = resources[name]["Properties"]["Environment"]["Variables"]
                self.assertEqual(
                    variables["GATCHA_TABLE_NAME"], {"Ref": "GatchaTableName"}
                )
                if name == "InteractionsFunction":
                    self.assertNotIn("GATCHA_QUEUE_URL", variables)
                else:
                    self.assertEqual(
                        variables["GATCHA_QUEUE_URL"], {"Ref": "GatchaQueueUrl"}
                    )
        self.assertEqual(
            resources["GatchaQueueConsumer"]["Properties"]["EventSourceArn"],
            {"Ref": "GatchaQueueArn"},
        )
        for role in ("FunctionRole", "WorkerRole", "SchedulerFunctionRole"):
            statements = [
                statement
                for policy in resources[role]["Properties"]["Policies"]
                for statement in policy["PolicyDocument"]["Statement"]
            ]
            for statement in statements:
                actions = statement["Action"]
                actions = [actions] if isinstance(actions, str) else actions
                if any(action.startswith("sqs:") for action in actions):
                    self.assertEqual(statement["Resource"], {"Ref": "GatchaQueueArn"})
                if any(action.startswith("dynamodb:") for action in actions):
                    self.assertIn(
                        statement["Resource"],
                        ({"Ref": "GatchaTableArn"}, {"Ref": "MasterTableArn"}),
                    )

    def test_master_table_is_read_only_and_unavailable_to_scheduler(self):
        resources = self.application["Resources"]
        worker = resources["GatchaWorkerFunction"]["Properties"]["Environment"][
            "Variables"
        ]
        self.assertEqual(worker["MASTER_TABLE_NAME"], {"Ref": "MasterTableName"})
        for name in ("GatchaSchedulerFunction",):
            self.assertNotIn(
                "MASTER_TABLE_NAME",
                resources[name]["Properties"]["Environment"]["Variables"],
            )
        statements = [
            statement
            for policy in resources["WorkerRole"]["Properties"]["Policies"]
            for statement in policy["PolicyDocument"]["Statement"]
        ]
        master = [
            statement
            for statement in statements
            if statement["Resource"] == {"Ref": "MasterTableArn"}
        ]
        self.assertEqual(len(master), 1)
        self.assertEqual(master[0]["Action"], "dynamodb:GetItem")
        self.assertFalse(
            any(statement["Action"] == "execute-api:Invoke" for statement in statements)
        )
        self.assertNotIn("WebLookupApiId", self.application["Parameters"])
        self.assertNotIn("WebLookupRegion", self.application["Parameters"])

    def test_intake_can_execute_commands_without_sqs_permission(self):
        statements = [
            statement
            for policy in self.application["Resources"]["FunctionRole"]["Properties"][
                "Policies"
            ]
            for statement in policy["PolicyDocument"]["Statement"]
        ]
        writes = [
            statement
            for statement in statements
            if isinstance(statement["Action"], list)
            and any(action.startswith("dynamodb:") for action in statement["Action"])
        ]
        self.assertEqual(len(writes), 1)
        self.assertEqual(
            writes[0]["Action"],
            [
                "dynamodb:GetItem",
                "dynamodb:Query",
                "dynamodb:PutItem",
                "dynamodb:UpdateItem",
                "dynamodb:DeleteItem",
            ],
        )
        self.assertNotIn("Condition", writes[0])
        self.assertFalse(any("sqs:" in str(item["Action"]) for item in statements))
        master = next(
            item for item in statements if item["Resource"] == {"Ref": "MasterTableArn"}
        )
        self.assertEqual(master["Action"], "dynamodb:GetItem")
        self.assertEqual(
            master["Condition"]["ForAllValues:StringLike"]["dynamodb:LeadingKeys"],
            ["DISCORD#*"],
        )
        self.assertTrue(
            any(item["Action"] == "ssm:GetParameter" for item in statements)
        )
        kms = next(item for item in statements if item["Action"] == "kms:Decrypt")
        self.assertIn("kms:ViaService", kms["Condition"]["StringEquals"])
        self.assertIn(
            "kms:EncryptionContext:PARAMETER_ARN", kms["Condition"]["StringEquals"]
        )
        self.assertEqual(
            self.application["Resources"]["InteractionsFunction"]["Properties"][
                "Environment"
            ]["Variables"]["MASTER_TABLE_NAME"],
            {"Ref": "MasterTableName"},
        )


class ApplicationResourcesTests(InfrastructureFixture):
    def test_persistent_resources_are_owned_only_by_the_stateful_stack(self):
        self.assertFalse(
            any(
                value["Type"] in ("AWS::DynamoDB::Table", "AWS::SQS::Queue")
                for value in self.application["Resources"].values()
            )
        )
