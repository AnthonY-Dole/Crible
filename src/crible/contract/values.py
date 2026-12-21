from __future__ import annotations

import datetime as dt
import math
import re
from typing import Any

from .model import (
    DATE_RE,
    DATETIME_RE,
    INT_MAX,
    INT_MIN,
    INTEGER_RE,
    NUMBER_RE,
    ContractError,
    _is_int,
)


def validate_integer(value: str) -> int | None:
    if not INTEGER_RE.fullmatch(value):
        return None
    number = int(value)
    if number < INT_MIN or number > INT_MAX:
        return None
    return number


def validate_number(value: str) -> float | None:
    if not NUMBER_RE.fullmatch(value):
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def validate_boolean(value: str) -> bool | None:
    if value == "true":
        return True
    if value == "false":
        return False
    return None


def validate_date(value: str) -> dt.date | None:
    if not DATE_RE.fullmatch(value) or value.startswith("0000"):
        return None
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        return None


def validate_datetime(value: str) -> dt.datetime | None:
    if not DATETIME_RE.fullmatch(value) or value.startswith("0000"):
        return None
    try:
        return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def parse_value(type_name: str, value: str) -> Any:
    """Parse a raw CSV string with the strict contract rules; None means invalid."""
    if type_name == "string":
        return value
    if type_name == "integer":
        return validate_integer(value)
    if type_name == "number":
        return validate_number(value)
    if type_name == "boolean":
        return validate_boolean(value)
    if type_name == "date":
        return validate_date(value)
    if type_name == "datetime":
        return validate_datetime(value)
    return None


def _normalize_rule_value(type_name: str, rule_name: str, value: Any) -> Any:
    where = f"rule {rule_name!r}"
    if rule_name == "regex":
        if not isinstance(value, str):
            raise ContractError(f"{where} must be a string")
        try:
            re.compile(value)
        except re.error as exc:
            raise ContractError(f"{where} is not a valid regular expression: {exc}") from exc
        return value

    if rule_name == "max_length":
        if not _is_int(value) or value < 0:
            raise ContractError(f"{where} must be a non-negative integer")
        return value

    if rule_name == "in":
        if not isinstance(value, list):
            raise ContractError(f"{where} must be a list of typed values")
        if not value:
            raise ContractError(f"{where} must contain at least one value")
        result = []
        for item in value:
            if item is None:
                raise ContractError(f"{where} cannot contain null")
            result.append(_normalize_scalar(type_name, item, where))
        return result

    if rule_name in ("min", "max"):
        return _normalize_scalar(type_name, value, where)

    raise ContractError(f"unknown rule {rule_name!r}")


def _normalize_scalar(type_name: str, value: Any, where: str) -> Any:
    if type_name == "string":
        if not isinstance(value, str):
            raise ContractError(f"{where} value must be a string")
        return value

    if type_name == "integer":
        if not _is_int(value) or value < INT_MIN or value > INT_MAX:
            raise ContractError(f"{where} value must be an integer in BIGINT range")
        return value

    if type_name == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ContractError(f"{where} value must be a finite number")
        number = float(value)
        if not math.isfinite(number):
            raise ContractError(f"{where} value must be a finite number")
        return number

    if type_name == "boolean":
        if not isinstance(value, bool):
            raise ContractError(f"{where} value must be a boolean")
        return value

    if type_name == "date":
        if isinstance(value, dt.datetime):
            raise ContractError(f"{where} value must be a date")
        if isinstance(value, dt.date):
            return value.isoformat()
        if isinstance(value, str) and validate_date(value) is not None:
            return value
        raise ContractError(f"{where} value must be a valid ISO date YYYY-MM-DD")

    if type_name == "datetime":
        if isinstance(value, dt.datetime):
            return value.isoformat()
        if isinstance(value, str) and validate_datetime(value) is not None:
            return value
        raise ContractError(f"{where} value must be a valid ISO datetime")

    raise ContractError(f"unknown type {type_name!r}")


def _comparable(type_name: str, value: Any) -> Any:
    if type_name in ("integer", "number"):
        return value
    if type_name == "date":
        return dt.date.fromisoformat(value)
    if type_name == "datetime":
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.astimezone(dt.timezone.utc)
    return value
