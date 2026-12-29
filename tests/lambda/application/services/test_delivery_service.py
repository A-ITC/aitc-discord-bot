"""Tests for lambda/application/services/delivery_service.py."""

from unittest.mock import Mock
from application.dto.prepared_work import PreparedWork
from domain.entities.work import Work
from domain.errors import Retryable, WorkUnavailable
from domain.value_objects.source_info import PublishedMessage
from ports.execution import DeliveryExecution
from tests.support.gatcha import CHANNEL, DEST, NOW, SENT, SOURCE, job
from tests.support.port_boundaries import ConsumerContractFixture
from tests.support.dependency_rules import assert_inward_dependencies
import unittest


class ConsumerContractTests(ConsumerContractFixture):
    def test_delivery_uses_only_delivery_state_history_and_lock_contracts(self):
        fixture = self.delivery()
        execution = Mock(spec_set=DeliveryExecution)
        fixture.service.deliver(job(), execution)
        execution.sending.assert_called_once_with(
            source_channel_id=CHANNEL, message_id="first", source_url="source-url"
        )
        self.assertEqual(
            execution.delivered.call_args.kwargs["posted_message_id"], SENT
        )
        fixture.locks.acquire.assert_called_once_with(
            DEST, SOURCE, "MANUAL", "job1", NOW
        )
        fixture.locks.release.assert_called_once_with(DEST, SOURCE, "MANUAL", "job1")

    def test_semantic_unavailability_skips_and_disables_only_confirmed_deletions(self):
        for stage in ("prepare", "post"):
            for deleted in (False, True):
                with self.subTest(stage=stage, deleted=deleted):
                    fixture = self.delivery()
                    first, second = (
                        Work(CHANNEL, "first", True),
                        Work(CHANNEL, "second", True),
                    )
                    fixture.works.list_by_channel.return_value = [first, second]
                    fixture.preparer.prepare.side_effect = lambda work, *_: (
                        PreparedWork(
                            work.channel_id, work.message_id, "source-url", {}, []
                        )
                    )
                    operation = (
                        fixture.preparer.prepare
                        if stage == "prepare"
                        else fixture.publisher.reply
                    )
                    operation.side_effect = [
                        WorkUnavailable(deleted=deleted),
                        PreparedWork(CHANNEL, "second", "source-url", {}, [])
                        if stage == "prepare"
                        else PublishedMessage(SENT),
                    ]
                    execution = Mock(spec_set=DeliveryExecution)
                    fixture.service.deliver(job(), execution)
                    self.assertEqual(fixture.works.disable.call_count, int(deleted))
                    if deleted:
                        fixture.works.disable.assert_called_once_with(
                            SOURCE, CHANNEL, "first"
                        )
                    self.assertEqual(
                        execution.prepare_again.call_count, int(stage == "post")
                    )
                    self.assertEqual(fixture.preparer.prepare.call_args.args[0], second)
                    execution.delivered.assert_called_once()
                    fixture.locks.release.assert_called_once()

    def test_locks_are_released_when_preparation_fails(self):
        fixture = self.delivery()
        fixture.preparer.prepare.side_effect = Retryable()
        with self.assertRaises(Retryable):
            fixture.service.deliver(job(), Mock(spec_set=DeliveryExecution))
        fixture.locks.release.assert_called_once()
        fixture.publisher.post.assert_not_called()
        fixture.publisher.reply.assert_not_called()


class DependencyDirectionTests(unittest.TestCase):
    def test_imports_only_inward_dependencies(self):
        assert_inward_dependencies(
            self,
            "application/services/delivery_service.py",
            {"adapters", "botocore", "boto3", "composition"},
        )
