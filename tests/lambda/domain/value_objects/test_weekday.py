"""Tests for lambda/domain/value_objects/weekday.py."""

from dataclasses import FrozenInstanceError
import unittest
from domain.errors import InvalidCommand
from domain.value_objects.weekday import Weekday
from tests.support.dependency_rules import assert_inward_dependencies


class WeekdayTests(unittest.TestCase):
    def test_valid_weekdays_keep_their_value_and_convert_to_schedule_numbers(self):
        for index, value in enumerate(
            ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")
        ):
            with self.subTest(day=value):
                weekday = Weekday(value)
                self.assertEqual(weekday.value, value)
                self.assertEqual(weekday.index, index)

    def test_invalid_values_raise_a_validation_exception(self):
        for value in (
            "",
            "mon",
            "MON ",
            " MON",
            "MON,FRI",
            "UNKNOWN",
            "月曜",
            None,
            0,
            True,
            [],
            {},
        ):
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(InvalidCommand, "曜日は月曜〜日曜"),
            ):
                Weekday(value)

    def test_weekdays_compare_and_hash_by_value(self):
        self.assertEqual(Weekday("MON"), Weekday("MON"))
        self.assertNotEqual(Weekday("MON"), Weekday("TUE"))
        self.assertEqual(len({Weekday("MON"), Weekday("MON"), Weekday("TUE")}), 2)

    def test_weekday_value_cannot_be_changed_after_validation(self):
        weekday = Weekday("MON")
        with self.assertRaises(FrozenInstanceError):
            weekday.value = "UNKNOWN"
        self.assertEqual(weekday.value, "MON")


class DependencyDirectionTests(unittest.TestCase):
    def test_imports_only_inward_dependencies(self):
        assert_inward_dependencies(
            self,
            "domain/value_objects/weekday.py",
            {"botocore", "boto3", "composition", "adapters", "application"},
        )
