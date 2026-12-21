from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

TYPES = ("string", "integer", "number", "boolean", "date", "datetime")
NO_ARG_RULES = {"not_null", "unique"}
ARG_RULES = {"in", "regex", "min", "max", "max_length"}
ALL_RULES = NO_ARG_RULES | ARG_RULES
RULE_TYPES = {
    "not_null": set(TYPES),
    "unique": set(TYPES),
    "in": set(TYPES),
    "regex": {"string"},
    "max_length": {"string"},
    "min": {"integer", "number", "date", "datetime"},
    "max": {"integer", "number", "date", "datetime"},
}

INTEGER_PATTERN = r"[+-]?[0-9]+"
NUMBER_PATTERN = r"[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?"
DATE_PATTERN = r"[0-9]{4}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12][0-9]|3[01])"
DATETIME_PATTERN = (
    DATE_PATTERN
    + r"T(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9](?:\.[0-9]+)?"
    + r"(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])?"
)

INTEGER_RE = re.compile(f"^{INTEGER_PATTERN}$")
NUMBER_RE = re.compile(f"^{NUMBER_PATTERN}$")
DATE_RE = re.compile(f"^{DATE_PATTERN}$")
DATETIME_RE = re.compile(f"^{DATETIME_PATTERN}$")

INT_MIN = -(2**63)
INT_MAX = 2**63 - 1


class ContractError(ValueError):
    """The YAML contract is unreadable or invalid."""


@dataclass
class Rule:
    name: str
    value: Any = None


@dataclass
class Column:
    name: str
    type: str
    rules: list[Rule] = field(default_factory=list)

    def rule(self, name: str) -> Rule | None:
        return next((r for r in self.rules if r.name == name), None)


@dataclass
class Contract:
    name: str
    columns: list[Column]

    @property
    def column_names(self) -> list[str]:
        return [c.name for c in self.columns]


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)
