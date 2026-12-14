"""Deployment contracts between the application and persistent infrastructure."""
import ast
from pathlib import Path
import unittest

from cfnlint.decode import decode


ROOT = Path(__file__).resolve().parents[1]


class InfrastructureTests(unittest.TestCase):
    """CloudFormationの構成と、実行コードが依存する契約を検証する。
    永続リソースの分離、キューの再試行条件、環境変数とIAM権限を確認する。
    テンプレートを読み取るだけで、AWSリソースの作成や更新は行わない。"""
    @classmethod
    def setUpClass(cls):
        cls.application, errors = decode(str(ROOT / 'template.yaml'))
        if errors:
            raise AssertionError(errors)
        cls.stateful, errors = decode(str(ROOT / 'stateful.template.yaml'))
        if errors:
            raise AssertionError(errors)

    def test_all_lambdas_use_native_json_logging_at_info_level(self):
        for name, resource in self.application['Resources'].items():
            if resource['Type'] == 'AWS::Lambda::Function':
                with self.subTest(function=name):
                    config = resource['Properties']['LoggingConfig']
                    self.assertEqual(config['LogFormat'], 'JSON')
                    self.assertEqual(config['ApplicationLogLevel'], 'INFO')

    def test_lambda_handlers_have_separate_source_modules(self):
        functions = {name: resource['Properties']['Handler']
                     for name, resource in self.application['Resources'].items()
                     if resource['Type'] == 'AWS::Lambda::Function'}
        modules = set()
        for name, handler in functions.items():
            with self.subTest(function=name):
                module, function = handler.rsplit('.', 1)
                self.assertNotIn(module, modules)
                modules.add(module)
                source = ROOT / 'lambda' / (module.replace('.', '/') + '.py')
                tree = ast.parse(source.read_text(encoding='utf-8'))
                entry = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == function)
                self.assertEqual([arg.arg for arg in entry.args.args], ['event', 'context'])

    def test_persistent_resources_are_owned_only_by_the_stateful_stack(self):
        resources = self.stateful['Resources']
        self.assertEqual({name: value['Type'] for name, value in resources.items()}, {
            'ObjectTable': 'AWS::DynamoDB::Table',
            'MasterTable': 'AWS::DynamoDB::Table',
            'GatchaQueue': 'AWS::SQS::Queue',
            'GatchaDeadLetterQueue': 'AWS::SQS::Queue',
        })
        self.assertFalse(any(value['Type'] in ('AWS::DynamoDB::Table', 'AWS::SQS::Queue')
                             for value in self.application['Resources'].values()))
        for name, resource in resources.items():
            with self.subTest(resource=name):
                self.assertEqual(resource['DeletionPolicy'], 'Retain')
                self.assertEqual(resource['UpdateReplacePolicy'], 'Retain')
        table = resources['ObjectTable']['Properties']
        environment = self.stateful['Parameters']['Environment']
        self.assertEqual(environment['AllowedValues'], ['dev', 'prod'])
        self.assertEqual(environment['Default'], 'prod')
        self.assertEqual(table['TableName'], {'Fn::Sub': 'aitc-discord-bot-object-${Environment}'})
        self.assertTrue(table['PointInTimeRecoverySpecification']['PointInTimeRecoveryEnabled'])
        self.assertTrue(table['SSESpecification']['SSEEnabled'])
        master = resources['MasterTable']['Properties']
        self.assertEqual(master['TableName'], {'Fn::Sub': 'aitc-discord-bot-master-${Environment}'})
        self.assertTrue(master['PointInTimeRecoverySpecification']['PointInTimeRecoveryEnabled'])
        self.assertTrue(master['SSESpecification']['SSEEnabled'])

    def test_queue_retry_and_visibility_contract_survives_the_split(self):
        queue = self.stateful['Resources']['GatchaQueue']['Properties']
        dead_letter = self.stateful['Resources']['GatchaDeadLetterQueue']['Properties']
        self.assertEqual(queue['VisibilityTimeout'], 90)
        self.assertEqual(queue['MessageRetentionPeriod'], 900)
        self.assertEqual(dead_letter['MessageRetentionPeriod'], 1209600)
        self.assertEqual(queue['RedrivePolicy'], {
            'deadLetterTargetArn': {'Fn::GetAtt': ['GatchaDeadLetterQueue', 'Arn']},
            'maxReceiveCount': 5,
        })
        self.assertTrue(queue['SqsManagedSseEnabled'] and dead_letter['SqsManagedSseEnabled'])
        worker = self.application['Resources']['GatchaWorkerFunction']['Properties']
        self.assertLess(worker['Timeout'], queue['VisibilityTimeout'])

    def test_intake_can_finish_aws_work_after_sending_the_initial_discord_callback(self):
        resources = self.application['Resources']
        self.assertEqual(resources['InteractionsFunction']['Properties']['Timeout'], 25)
        integration_timeout = resources['Integration']['Properties']['TimeoutInMillis']
        self.assertEqual(integration_timeout, 30000)
        self.assertGreater(integration_timeout, resources['InteractionsFunction']['Properties']['Timeout'] * 1000)

    def test_application_uses_the_stateful_output_contract_for_all_references(self):
        parameters = {'MasterTableName', 'MasterTableArn', 'GatchaTableName', 'GatchaTableArn', 'GatchaQueueUrl',
                      'GatchaQueueArn', 'GatchaDeadLetterQueueUrl'}
        self.assertTrue(parameters <= self.application['Parameters'].keys())
        self.assertEqual(parameters, self.stateful['Outputs'].keys())
        resources = self.application['Resources']
        for name in ('InteractionsFunction', 'GatchaWorkerFunction', 'GatchaSchedulerFunction'):
            with self.subTest(function=name):
                variables = resources[name]['Properties']['Environment']['Variables']
                self.assertEqual(variables['GATCHA_TABLE_NAME'], {'Ref': 'GatchaTableName'})
                self.assertEqual(variables['GATCHA_QUEUE_URL'], {'Ref': 'GatchaQueueUrl'})
        self.assertEqual(resources['GatchaQueueConsumer']['Properties']['EventSourceArn'], {'Ref': 'GatchaQueueArn'})
        for role in ('FunctionRole', 'WorkerRole', 'SchedulerFunctionRole'):
            statements = [statement for policy in resources[role]['Properties']['Policies']
                          for statement in policy['PolicyDocument']['Statement']]
            for statement in statements:
                actions = statement['Action']
                actions = [actions] if isinstance(actions, str) else actions
                if any(action.startswith('sqs:') for action in actions):
                    self.assertEqual(statement['Resource'], {'Ref': 'GatchaQueueArn'})
                if any(action.startswith('dynamodb:') for action in actions):
                    self.assertIn(statement['Resource'], ({'Ref': 'GatchaTableArn'}, {'Ref': 'MasterTableArn'}))

    def test_master_table_is_read_only_for_worker_and_not_available_to_other_lambdas(self):
        resources = self.application['Resources']
        worker = resources['GatchaWorkerFunction']['Properties']['Environment']['Variables']
        self.assertEqual(worker['MASTER_TABLE_NAME'], {'Ref': 'MasterTableName'})
        for name in ('InteractionsFunction', 'GatchaSchedulerFunction'):
            self.assertNotIn('MASTER_TABLE_NAME', resources[name]['Properties']['Environment']['Variables'])
        statements = [statement for policy in resources['WorkerRole']['Properties']['Policies']
                      for statement in policy['PolicyDocument']['Statement']]
        master = [statement for statement in statements if statement['Resource'] == {'Ref': 'MasterTableArn'}]
        self.assertEqual(len(master), 1)
        self.assertEqual(master[0]['Action'], 'dynamodb:GetItem')
        self.assertFalse(any(statement['Action'] == 'execute-api:Invoke' for statement in statements))
        self.assertNotIn('WebLookupApiId', self.application['Parameters'])
        self.assertNotIn('WebLookupRegion', self.application['Parameters'])

    def test_intake_can_only_write_command_history_in_dynamodb(self):
        statements = [statement for policy in self.application['Resources']['FunctionRole']['Properties']['Policies']
                      for statement in policy['PolicyDocument']['Statement']]
        writes = [statement for statement in statements if isinstance(statement['Action'], list)
                  and any(action.startswith('dynamodb:') for action in statement['Action'])]
        self.assertEqual(len(writes), 1)
        self.assertEqual(writes[0]['Action'], ['dynamodb:PutItem', 'dynamodb:UpdateItem'])
        self.assertEqual(writes[0]['Condition'], {
            'ForAllValues:StringLike': {'dynamodb:LeadingKeys': ['SLASH_COMMANDS_HISTORY|*']}})


if __name__ == '__main__':
    unittest.main()
