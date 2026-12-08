from dataclasses import FrozenInstanceError
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lambda'))
from discord_bot.gatcha.errors import InvalidCommand
from discord_bot.gatcha.valueobjects.weekday import Weekday


class WeekdayTests(unittest.TestCase):
    """曜日を表す値オブジェクトの検証と不変性を確認する。
    有効な選択値から曜日番号への変換、不正値の拒否を検証する。
    値に基づく比較とハッシュの動作も固定する。"""
    def test_valid_weekdays_keep_their_value_and_convert_to_schedule_numbers(self):
        for index, value in enumerate(('MON', 'TUE', 'WED', 'THU', 'FRI', 'SAT', 'SUN')):
            with self.subTest(day=value):
                weekday = Weekday(value)
                self.assertEqual(weekday.value, value)
                self.assertEqual(weekday.index, index)

    def test_invalid_values_raise_a_validation_exception(self):
        for value in ('', 'mon', 'MON ', ' MON', 'MON,FRI', 'UNKNOWN', '月曜',
                      None, 0, True, [], {}):
            with self.subTest(value=value), self.assertRaisesRegex(InvalidCommand, '曜日は月曜〜日曜'):
                Weekday(value)

    def test_weekdays_compare_and_hash_by_value(self):
        self.assertEqual(Weekday('MON'), Weekday('MON'))
        self.assertNotEqual(Weekday('MON'), Weekday('TUE'))
        self.assertEqual(len({Weekday('MON'), Weekday('MON'), Weekday('TUE')}), 2)

    def test_weekday_value_cannot_be_changed_after_validation(self):
        weekday = Weekday('MON')
        with self.assertRaises(FrozenInstanceError):
            weekday.value = 'UNKNOWN'
        self.assertEqual(weekday.value, 'MON')


if __name__ == '__main__':
    unittest.main()
