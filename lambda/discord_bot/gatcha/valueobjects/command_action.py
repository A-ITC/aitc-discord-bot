from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class CommandAction:
    command: str
    sub_command: str
