"""Tests for stateful.template.yaml."""

from tests.support.infrastructure import InfrastructureFixture


class StatefulTemplateTests(InfrastructureFixture):
    def test_persistent_resources_are_retained_and_configured(self):
        resources = self.stateful["Resources"]
        self.assertEqual(
            {name: value["Type"] for name, value in resources.items()},
            {
                "ObjectTable": "AWS::DynamoDB::Table",
                "MasterTable": "AWS::DynamoDB::Table",
                "GatchaQueue": "AWS::SQS::Queue",
                "GatchaDeadLetterQueue": "AWS::SQS::Queue",
            },
        )
        for name, resource in resources.items():
            with self.subTest(resource=name):
                self.assertEqual(resource["DeletionPolicy"], "Retain")
                self.assertEqual(resource["UpdateReplacePolicy"], "Retain")
        table = resources["ObjectTable"]["Properties"]
        environment = self.stateful["Parameters"]["Environment"]
        self.assertEqual(environment["AllowedValues"], ["dev", "prod"])
        self.assertEqual(environment["Default"], "prod")
        self.assertEqual(
            table["TableName"], {"Fn::Sub": "aitc-discord-bot-object-${Environment}"}
        )
        self.assertTrue(
            table["PointInTimeRecoverySpecification"]["PointInTimeRecoveryEnabled"]
        )
        self.assertTrue(table["SSESpecification"]["SSEEnabled"])
        master = resources["MasterTable"]["Properties"]
        self.assertEqual(
            master["TableName"], {"Fn::Sub": "aitc-discord-bot-master-${Environment}"}
        )
        self.assertTrue(
            master["PointInTimeRecoverySpecification"]["PointInTimeRecoveryEnabled"]
        )
        self.assertTrue(master["SSESpecification"]["SSEEnabled"])
