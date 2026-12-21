from __future__ import annotations

from typing import Any

from ..contract import DATE_PATTERN, DATETIME_PATTERN, INTEGER_PATTERN, NUMBER_PATTERN
from ..errors import CribleError
from .connection import sql_str


def _valid_nonnull_sql(type_name: str, raw: str) -> str:
    if type_name == "string":
        return f"({raw} IS NOT NULL)"
    if type_name == "integer":
        return (
            f"(regexp_full_match({raw}, {sql_str('^' + INTEGER_PATTERN + '$')}) "
            f"AND TRY_CAST({raw} AS BIGINT) IS NOT NULL)"
        )
    if type_name == "number":
        cast = f"TRY_CAST({raw} AS DOUBLE)"
        return (
            f"(regexp_full_match({raw}, {sql_str('^' + NUMBER_PATTERN + '$')}) "
            f"AND {cast} IS NOT NULL AND isfinite({cast}))"
        )
    if type_name == "boolean":
        return f"({raw} IN ('true', 'false'))"
    if type_name == "date":
        return (
            f"(regexp_full_match({raw}, {sql_str('^' + DATE_PATTERN + '$')}) "
            f"AND substr({raw}, 1, 4) <> '0000' "
            f"AND TRY_CAST({raw} AS DATE) IS NOT NULL)"
        )
    if type_name == "datetime":
        return (
            f"(regexp_full_match({raw}, {sql_str('^' + DATETIME_PATTERN + '$')}) "
            f"AND substr({raw}, 1, 4) <> '0000' "
            f"AND TRY_CAST({raw} AS TIMESTAMPTZ) IS NOT NULL)"
        )
    raise CribleError(f"unknown type {type_name!r}")


def type_ok_sql(type_name: str, raw: str) -> str:
    if type_name == "string":
        return "TRUE"
    valid = _valid_nonnull_sql(type_name, raw)
    return f"(CASE WHEN {raw} IS NULL THEN TRUE ELSE COALESCE({valid}, FALSE) END)"


def typed_sql(type_name: str, raw: str) -> str:
    if type_name == "string":
        return raw
    valid = _valid_nonnull_sql(type_name, raw)
    if type_name == "integer":
        return f"CASE WHEN {valid} THEN TRY_CAST({raw} AS BIGINT) END"
    if type_name == "number":
        return f"CASE WHEN {valid} THEN TRY_CAST({raw} AS DOUBLE) END"
    if type_name == "boolean":
        return f"CASE WHEN {raw} IN ('true', 'false') THEN {raw} = 'true' END"
    if type_name == "date":
        return f"CASE WHEN {valid} THEN TRY_CAST({raw} AS DATE) END"
    if type_name == "datetime":
        return f"CASE WHEN {valid} THEN TRY_CAST({raw} AS TIMESTAMPTZ) END"
    raise CribleError(f"unknown type {type_name!r}")


def sql_typed_literal(type_name: str, value: Any) -> str:
    if type_name == "string":
        return sql_str(value)
    if type_name == "integer":
        return str(int(value))
    if type_name == "number":
        return repr(float(value))
    if type_name == "boolean":
        return "TRUE" if value else "FALSE"
    if type_name == "date":
        return f"CAST({sql_str(value)} AS DATE)"
    if type_name == "datetime":
        return f"CAST({sql_str(value)} AS TIMESTAMPTZ)"
    raise CribleError(f"unknown type {type_name!r}")
