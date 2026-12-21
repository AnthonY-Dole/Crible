from __future__ import annotations

from pathlib import Path
from typing import Any

import duckdb

from ..contract import ContractError, load_contract
from ..engine import connect, fetchone_rows
from ..errors import CribleError
from ..files import prepare_inputs, resolve_inputs
from ..validation import _build_base, _build_errors


def perform_explain(
    *,
    contract_path: str | Path,
    input_pattern: str,
    row_number: int,
) -> dict[str, Any]:
    if row_number < 1:
        raise CribleError("--row must be a positive integer")
    try:
        contract = load_contract(contract_path)
    except ContractError as exc:
        raise CribleError(str(exc)) from exc

    resolved = resolve_inputs([input_pattern])
    if len(resolved) != 1:
        raise CribleError("explain accepts exactly one input file")
    files, _ = prepare_inputs(
        [str(resolved[0])], expected_columns=contract.column_names
    )
    item = files[0]

    con = connect()
    try:
        try:
            _build_base(
                con,
                contract,
                files,
                delimiter=",",
                duckdb_encoding="utf-8",
            )
            _build_errors(con, contract)
            total_rows = con.execute(
                "SELECT count(*) FROM _crible_base WHERE file_idx = 0"
            ).fetchone()[0]
        except duckdb.Error as exc:
            raise CribleError(
                f"{item.relpath}: corrupted CSV or read error: {str(exc).splitlines()[0]}"
            ) from exc

        if row_number > int(total_rows):
            raise CribleError(
                f"row {row_number} is out of range: {item.relpath} has {int(total_rows)} data row(s)"
            )

        selected = ["c" + str(i) for i in range(len(contract.columns))]
        selected += [f"t{i}" for i in range(len(contract.columns))]
        selected += [f"CAST(t{i} AS VARCHAR)" for i in range(len(contract.columns))]
        selected += [f"ok{i}" for i in range(len(contract.columns))]
        row = con.execute(
            f"SELECT {', '.join(selected)} FROM _crible_base "
            f"WHERE file_idx = 0 AND row = {row_number}"
        ).fetchone()
        assert row is not None
        n = len(contract.columns)
        raw_values = list(row[0:n])
        ok_values = list(row[3 * n : 4 * n])
        typed_values = list(row[2 * n : 3 * n])

        error_map: dict[tuple[str, str], str] = {}
        errors: list[dict[str, Any]] = []
        cur = con.execute(
            "SELECT col, rule, val, msg FROM _crible_errors "
            f"WHERE file_idx = 0 AND row = {row_number} "
            "ORDER BY col_order, rule_order"
        )
        for err in fetchone_rows(cur):
            entry = {
                "column": err[0],
                "rule": err[1],
                "value": err[2],
                "message": err[3],
            }
            errors.append(entry)
            error_map[(str(err[0]), str(err[1]))] = str(err[3])

        column_reports: list[dict[str, Any]] = []
        for i, column in enumerate(contract.columns):
            raw = raw_values[i]
            type_valid = bool(ok_values[i]) if ok_values[i] is not None else True
            typed = typed_values[i] if type_valid and raw is not None else None
            rule_reports = []
            for rule in column.rules:
                failed = (column.name, rule.name) in error_map
                rule_reports.append(
                    {
                        "rule": rule.name,
                        "parameters": rule.value,
                        "passed": not failed,
                        "message": error_map.get((column.name, rule.name), "passed"),
                    }
                )
            column_reports.append(
                {
                    "column": column.name,
                    "type": column.type,
                    "raw": raw,
                    "typed": typed,
                    "type_valid": type_valid,
                    "rules": rule_reports,
                }
            )

        return {
            "file": item.relpath,
            "row": row_number,
            "valid": len(errors) == 0,
            "columns": column_reports,
            "errors": errors,
        }
    except duckdb.Error as exc:
        raise CribleError(
            f"{item.relpath}: corrupted CSV or read error: {str(exc).splitlines()[0]}"
        ) from exc
    finally:
        con.close()
