from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ScheduleSlot:
    day: int
    hour: int

    def __post_init__(self):
        if type(self.day) is not int or not 0 <= self.day <= 6:
            raise ValueError("day must be an integer from 0 to 6")
        if type(self.hour) is not int or not 0 <= self.hour <= 23:
            raise ValueError("hour must be an integer from 0 to 23")
