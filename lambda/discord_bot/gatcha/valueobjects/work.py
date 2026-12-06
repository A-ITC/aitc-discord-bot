from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Work:
    channel_id: str
    message_id: str
    active: bool
    revision: str | None = None
