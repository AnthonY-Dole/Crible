from __future__ import annotations

from pathlib import Path
from typing import Any

import duckdb
import yaml

from ..engine import choose_prefix, connect, source_rows_sql, type_ok_sql
from ..errors import CribleError
from ..files import prepare_inputs

CANDIDATE_TYPES = ["boolean", "integer", "number", "date", "datetime"]
PROFILE_TYPES = ["string", *CANDIDATE_TYPES]


def perform_infer(inputs: list[str]) -> str:
    files, duckdb_encoding = prepare_inputs(inputs, require_same_header_order=True)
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
            f"CREATE OR REPLACE TEMP TABLE _crible_infer AS "
            f"SELECT {raw_cols} FROM ({source}) AS src LIMIT 10000"
        )
        expressions: list[str] = []
        for i in range(len(columns)):
            raw = f"c{i}"
            expressions.append(f"count(*) FILTER (WHERE {raw} IS NOT NULL) AS nonnull_{i}")
            expressions.append(f"count(*) FILTER (WHERE {raw} IS NULL) AS nulls_{i}")
            for type_name in CANDIDATE_TYPES:
                ok = type_ok_sql(type_name, raw)
                expressions.append(
                    f"count(*) FILTER (WHERE {raw} IS NOT NULL AND NOT ({ok})) AS fail_{type_name}_{i}"
                )
        row = con.execute(f"SELECT {', '.join(expressions)} FROM _crible_infer").fetchone()
        assert row is not None
        stride = 2 + len(CANDIDATE_TYPES)
        result_columns: list[dict[str, Any]] = []
        for i, name in enumerate(columns):
            nonnull = int(row[i * stride])
            nulls = int(row[i * stride + 1])
            offset = i * stride + 2
            failures = {
                type_name: int(row[offset + j])
                for j, type_name in enumerate(CANDIDATE_TYPES)
            }
            chosen = "string"
            if nonnull > 0:
                chosen = next(
                    (t for t in CANDIDATE_TYPES if failures[t] == 0), "string"
                )
            entry: dict[str, Any] = {"name": name, "type": chosen}
            if nonnull > 0 and nulls == 0:
                entry["rules"] = ["not_null"]
            result_columns.append(entry)
    except duckdb.Error as exc:
        raise CribleError(f"cannot infer inputs: {str(exc).splitlines()[0]}") from exc
    finally:
        con.close()

    first_path = Path(files[0].path)
    name = first_path.stem or "inferred"
    data = {"name": name, "columns": result_columns}
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
