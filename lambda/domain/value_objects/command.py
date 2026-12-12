"""Flat business command; options are validated by the selected strategy."""
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

@dataclass(frozen=True, slots=True)
class Command:
    name: str
    options: Mapping[str, Any] = field(default_factory=dict, repr=False)

@dataclass(frozen=True, slots=True)
class CommandContext:
    job_id: str
    guild_id: str
    channel_id: str
    timestamp: int
    created_at: int
    deadline: int
    roles: tuple[str, ...] = ()
    message_menu: bool = False
    trusted_legacy: bool = False

@dataclass(frozen=True, slots=True)
class CommandArguments:
    """Validated values, safe to use for an operation and its history identity."""
    values: Mapping[str, Any] = field(default_factory=dict)
    source_guild_id: str | None = None
