from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SourceChannel:
    channel_id: str
    active: bool
    revision: str | None = None
