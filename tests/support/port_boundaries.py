"""Shared fixtures for port boundaries tests."""

from types import SimpleNamespace
import unittest
from unittest.mock import Mock
from application.dto.prepared_work import PreparedWork
from application.services.delivery_service import DeliveryService
from application.services.work_preparer import WorkPreparer
from domain.entities.source_channel import SourceChannel
from domain.entities.work import Work
from domain.value_objects.source_info import PublishedMessage
from ports.delivery import DeliveryHistory, DeliveryLocks
from ports.gatcha import SourceStore, WorkStore, TimerStore, WorkPublisher
from tests.support.gatcha import CHANNEL, DEST, NOW, SENT


class ConsumerContractFixture(unittest.TestCase):
    def delivery(self):
        sources, works, timers = (
            Mock(spec_set=SourceStore),
            Mock(spec_set=WorkStore),
            Mock(spec_set=TimerStore),
        )
        history, locks = Mock(spec_set=DeliveryHistory), Mock(spec_set=DeliveryLocks)
        work = Work(CHANNEL, "first", True)
        sources.list_active.return_value = [SourceChannel(CHANNEL, True)]
        sources.find_by_id.return_value = SourceChannel(CHANNEL, True)
        works.list_by_channel.return_value = [work]
        works.find_by_id.return_value = work
        history.list_recent_successes.return_value = []
        preparer = Mock(spec_set=WorkPreparer)
        prepared = PreparedWork(CHANNEL, "first", "source-url", {"rendered": True}, [])
        preparer.prepare.return_value = prepared
        publisher = Mock(spec_set=WorkPublisher)
        publisher.reply.return_value = publisher.post.return_value = PublishedMessage(
            SENT
        )
        service = DeliveryService(
            sources=sources,
            works=works,
            timers=timers,
            history=history,
            locks=locks,
            preparer=preparer,
            publisher=publisher,
            guild_ids={DEST},
            clock=lambda: NOW,
            choose_work=lambda values: values[0],
        )
        return SimpleNamespace(
            service=service,
            works=works,
            locks=locks,
            preparer=preparer,
            publisher=publisher,
            prepared=prepared,
        )
