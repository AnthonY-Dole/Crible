from __future__ import annotations

from typing import Any

import duckdb

from ..engine import choose_prefix, connect, fetchone_rows, source_rows_sql, type_ok_sql
from ..errors import CribleError
from ..files import prepare_inputs
from .infer import CANDIDATE_TYPES, PROFILE_TYPES


def _empty_column_stats() -> dict[str, Any]:
    return {
        "lines": 0,
        "nulls": 0,
        "distinct": 0,
        "min": None,
        "max": None,
        "parse_failures": {type_name: 0 for type_name in PROFILE_TYPES},
    }


def _make_stats(row: tuple[Any, ...]) -> dict[str, Any]:
    return {
        "lines": int(row[0]),
        "nulls": int(row[1]),
        "distinct": int(row[2]),
        "min": row[3],
        "max": row[4],
        "parse_failures": {
            type_name: int(row[5 + i]) for i, type_name in enumerate(PROFILE_TYPES)
        },
    }


def _profile_aggregates(raw: str) -> str:
    exprs = [
        "count(*)",
        f"count(*) FILTER (WHERE {raw} IS NULL)",
        f"count(DISTINCT {raw})",
        f"min({raw})",
        f"max({raw})",
        "0",  # string values have no parse failures
    ]
    for type_name in CANDIDATE_TYPES:
        ok = type_ok_sql(type_name, raw)
        exprs.append(f"count(*) FILTER (WHERE {raw} IS NOT NULL AND NOT ({ok}))")
    return ", ".join(exprs)


def perform_profile(inputs: list[str]) -> dict[str, Any]:
    files, duckdb_encoding = prepare_inputs(inputs, require_same_header_set=True)
    columns = files[0].header
    con = connect()
    try:
        prefix = choose_prefix(columns)
        source = source_rows_sql(
            files,
            columns,
            delimiter=",",
            duckdb_encoding=duckdb_encoding,
            prefix=prefix,
            with_row_number=False,
            parallel=True,
        )
        raw_cols = ", ".join(f"c{i}" for i in range(len(columns)))
        con.execute(
            f"CREATE OR REPLACE TEMP TABLE _crible_profile AS "
            f"SELECT file_idx, {raw_cols} FROM ({source}) AS src"
        )

        per_file_columns = [
            {name: _empty_column_stats() for name in columns} for _ in files
        ]
        aggregate_columns = {name: _empty_column_stats() for name in columns}
        file_lines = [0 for _ in files]

        for i, name in enumerate(columns):
            expr_sql = _profile_aggregates(f"c{i}")
            cur = con.execute(
                f"SELECT file_idx, {expr_sql} FROM _crible_profile "
                f"GROUP BY file_idx ORDER BY file_idx"
            )
            for row in fetchone_rows(cur):
                idx = int(row[0])
                stats = _make_stats(tuple(row[1:]))
                per_file_columns[idx][name] = stats
                file_lines[idx] = max(file_lines[idx], stats["lines"])

            global_row = con.execute(
                f"SELECT {expr_sql} FROM _crible_profile"
            ).fetchone()
            assert global_row is not None
            aggregate_columns[name] = _make_stats(tuple(global_row))

        file_reports = [
            {
                "file": item.relpath,
                "input": str(item.path),
                "lines": file_lines[idx],
                "columns": per_file_columns[idx],
            }
            for idx, item in enumerate(files)
        ]
        return {
            "files": file_reports,
            "aggregate": {
                "lines": sum(file_lines),
                "columns": aggregate_columns,
            },
        }
    except duckdb.Error as exc:
        raise CribleError(
            f"cannot profile inputs: {str(exc).splitlines()[0]}"
        ) from exc
    finally:
        con.close()
