from __future__ import annotations

from typing import Any

import duckdb

from .contract import Contract
from .engine import (
    choose_prefix,
    read_csv_call,
    source_rows_sql,
    sql_str,
    sql_typed_literal,
    type_ok_sql,
    typed_sql,
)
from .errors import CribleError
from .files import InputFile


def _first_line(exc: BaseException) -> str:
    text = str(exc).strip()
    return text.splitlines()[0] if text else exc.__class__.__name__


def _pinpoint_corrupt(
    con: duckdb.DuckDBPyConnection,
    files: list[InputFile],
    *,
    delimiter: str,
    duckdb_encoding: str,
) -> list[str]:
    errors: list[str] = []
    for item in files:
        read = read_csv_call(
            [str(item.path)],
            item.header,
            delimiter=delimiter,
            duckdb_encoding=duckdb_encoding,
            skip=item.leading_blank_lines,
            parallel=True,
        )
        try:
            con.execute(f"SELECT count(*) FROM {read}").fetchone()
        except duckdb.Error as exc:
            errors.append(f"{item.relpath}: corrupted CSV or read error: {_first_line(exc)}")
    return errors


def _build_base(
    con: duckdb.DuckDBPyConnection,
    contract: Contract,
    files: list[InputFile],
    *,
    delimiter: str,
    duckdb_encoding: str,
) -> None:
    prefix = choose_prefix(contract.column_names)
    source_args = dict(
        files=files,
        columns=contract.column_names,
        delimiter=delimiter,
        duckdb_encoding=duckdb_encoding,
        prefix=prefix,
    )
    # The parallel scan catches corruptions (e.g. an unclosed final quote)
    # that DuckDB's single-threaded reader can silently drop.
    check_sql = source_rows_sql(
        **source_args, with_row_number=False, parallel=True
    )
    con.execute(f"SELECT count(*) FROM ({check_sql}) AS _crible_check").fetchone()
    source_sql = source_rows_sql(
        **source_args, with_row_number=True, parallel=False
    )

    count = len(contract.columns)
    raw_cols = [f"c{i}" for i in range(count)]
    typed_cols = [
        f"{typed_sql(column.type, f'c{i}')} AS t{i}"
        for i, column in enumerate(contract.columns)
    ]
    ok_cols = [
        f"{type_ok_sql(column.type, f'c{i}')} AS ok{i}"
        for i, column in enumerate(contract.columns)
    ]
    unique_indices = [
        i for i, column in enumerate(contract.columns) if column.rule("unique") is not None
    ]
    rn_cols = [
        f"row_number() OVER (PARTITION BY file_idx, c{i} ORDER BY row) AS rn{i}"
        for i in unique_indices
    ]

    inner = ", ".join(["file_idx", "row", *raw_cols, *typed_cols, *ok_cols, *rn_cols])
    outer = [
        "file_idx",
        "row",
        *raw_cols,
        *(f"t{i}" for i in range(count)),
        *(f"ok{i}" for i in range(count)),
        *(f"(c{i} IS NOT NULL AND rn{i} > 1) AS u{i}" for i in unique_indices),
    ]
    con.execute(
        "CREATE OR REPLACE TEMP TABLE _crible_base AS "
        f"SELECT {', '.join(outer)} "
        f"FROM (SELECT {inner} FROM ({source_sql}) AS src) AS validated"
    )


def _rule_condition(
    column: Any, rule: Any, idx: int, raw: str, typed: str
) -> tuple[str, str]:
    """Return the SQL error condition and human message for one rule."""
    name = rule.name
    if name == "not_null":
        return f"{raw} IS NULL", "value must not be null"
    if name == "unique":
        return f"u{idx}", "duplicate value"
    if name == "in":
        literals = ", ".join(
            sql_typed_literal(column.type, value) for value in rule.value
        )
        return (
            f"{raw} IS NOT NULL AND ({typed} IS NULL OR {typed} NOT IN ({literals}))",
            "value is not in the allowed list",
        )
    if name == "regex":
        return (
            f"{raw} IS NOT NULL AND NOT regexp_full_match({raw}, {sql_str(rule.value)})",
            "value does not match regex",
        )
    if name == "max_length":
        limit = int(rule.value)
        return f"{raw} IS NOT NULL AND length({raw}) > {limit}", (
            f"value length exceeds max_length {limit}"
        )
    if name in {"min", "max"}:
        operator = "<" if name == "min" else ">"
        wording = "less than" if name == "min" else "greater than"
        literal = sql_typed_literal(column.type, rule.value)
        return (
            f"{raw} IS NOT NULL AND ({typed} IS NULL OR {typed} {operator} {literal})",
            f"value is {wording} {name} {rule.value}",
        )
    raise CribleError(f"unknown rule {name!r}")


def _build_errors(con: duckdb.DuckDBPyConnection, contract: Contract) -> None:
    selects: list[str] = []
    for i, column in enumerate(contract.columns):
        raw = f"c{i}"

        def add_error(
            condition: str, rule: str, message: str, rule_order: int
        ) -> None:
            selects.append(
                "SELECT file_idx, row, "
                f"{i} AS col_order, {rule_order} AS rule_order, "
                f"{sql_str(column.name)} AS col, {sql_str(rule)} AS rule, "
                f"{raw} AS val, {sql_str(message)} AS msg "
                f"FROM _crible_base WHERE {condition}"
            )

        if column.type != "string":
            add_error(f"NOT ok{i}", "type", f"invalid {column.type} value", 0)
        for j, rule in enumerate(column.rules):
            condition, message = _rule_condition(column, rule, i, raw, f"t{i}")
            add_error(condition, rule.name, message, j + 1)

    if not selects:
        con.execute(
            "CREATE OR REPLACE TEMP TABLE _crible_errors ("
            "file_idx INTEGER, row BIGINT, col_order INTEGER, rule_order INTEGER, "
            "col VARCHAR, rule VARCHAR, val VARCHAR, msg VARCHAR)"
        )
    else:
        con.execute(
            "CREATE OR REPLACE TEMP TABLE _crible_errors AS "
            + " UNION ALL ".join(selects)
        )
    con.execute(
        "CREATE OR REPLACE TEMP TABLE _crible_rejected AS "
        "SELECT DISTINCT file_idx, row FROM _crible_errors"
    )
