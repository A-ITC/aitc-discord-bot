"""Tests for lambda/adapters/outbound/dynamodb/timer_repository.py."""

from domain.entities.timer import Timer
from tests.support.repositories import RepositoryFixture
from dataclasses import FrozenInstanceError
from decimal import Decimal
from unittest.mock import Mock
from botocore.exceptions import ClientError
from adapters.outbound.dynamodb import GatchaRepositories
from domain.value_objects.schedule_slot import ScheduleSlot


class RepositoryTests(RepositoryFixture):
    def test_timer_stop_removes_configuration_and_keeps_a_generation_tombstone(self):
        timers = self.repositories.timers
        values = dict(
            channel_id="channel",
            source_guild_id="source",
            slots=[{"day": 0, "hour": 9}],
        )
        self.assertTrue(timers.save("destination", revision="100", **values))
        self.assertEqual(timers.list_active()[0].source_guild_id, "source")
        self.assertTrue(timers.stop("destination", revision="102"))
        self.assertFalse(timers.save("destination", revision="101", **values))
        self.assertEqual(
            timers.find_by_guild("destination"),
            Timer(
                guild_id="destination",
                active=False,
                version="102",
                revision="102".zfill(20),
            ),
        )
        self.assertEqual(timers.list_active(), [])


class ReturnsImmutableEntitiesTests(RepositoryFixture):
    def test_returns_immutable_entities(self):
        raw_slots = [{"day": 0, "hour": 9}]
        self.repositories.timers.save(
            "destination",
            channel_id="channel",
            source_guild_id="source",
            slots=raw_slots,
            revision="100",
        )
        for value in (
            self.repositories.timers.find_by_guild("destination"),
            self.repositories.timers.list_active()[0],
        ):
            self.assertIsInstance(value, Timer)
            self.assertNotIsInstance(value, dict)
            with self.assertRaises(FrozenInstanceError):
                value.active = None

        self.assertEqual(value.slots, (ScheduleSlot(day=0, hour=9),))
        with self.assertRaises(FrozenInstanceError):
            value.slots[0].hour = 10
        raw_slots[0]["hour"] = 11
        self.table.items["TIMERS", "GUILD#destination"]["slots"][0]["hour"] = 12
        self.assertEqual(value.slots[0].hour, 9)


class DynamodbDecimalAttributesBecomePythonIntegersTests(RepositoryFixture):
    def test_dynamodb_decimal_attributes_become_python_integers(self):
        self.table.put(
            "TIMERS",
            "GUILD#destination",
            guild_id="destination",
            version="100",
            active=True,
            channel_id="channel",
            source_guild_id="source",
            slots=[{"day": Decimal("0"), "hour": Decimal("9")}],
        )
        slot = self.repositories.timers.find_by_guild("destination").slots[0]
        self.assertIs(type(slot.day), int)
        self.assertIs(type(slot.hour), int)


class MalformedItemsRaiseInsteadOfReturningPartialDataTests(RepositoryFixture):
    def test_malformed_items_raise_instead_of_returning_partial_data(self):
        self.table.put(
            "TIMERS",
            "GUILD#destination",
            guild_id="destination",
            version="100",
            channel_id="channel",
            source_guild_id="source",
            slots=[{"day": 7, "hour": 9}],
        )
        with self.assertRaises(ValueError):
            self.repositories.timers.list_active()


class MissingItemsReturnNoneTests(RepositoryFixture):
    def test_missing_items_return_none(self):
        self.assertIsNone(self.repositories.timers.find_by_guild("missing"))


class UnexpectedDynamodbFailuresAreNotConditionalConflictsTests(RepositoryFixture):
    def test_unexpected_dynamodb_failures_are_not_conditional_conflicts(self):
        for name, method, args, kwargs, operation in (
            ("timers", "stop", ("destination",), {"revision": "100"}, "put_item"),
        ):
            with self.subTest(method=method):
                table = Mock()
                getattr(table, operation).side_effect = ClientError(
                    {"Error": {"Code": "AccessDeniedException"}}, operation
                )
                repository = getattr(GatchaRepositories(table=table), name)
                with self.assertRaises(ClientError):
                    getattr(repository, method)(*args, **kwargs)
