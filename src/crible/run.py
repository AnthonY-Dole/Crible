from __future__ import annotations

import json
import math
import os
import secrets
import shutil
import tempfile
from pathlib import Path
from typing import Any

import duckdb

from .contract import ContractError, load_contract
from .engine import connect, fetchone_rows
from .errors import BlockingError, CribleError
from .files import InputFile, prepare_inputs
from .outputs import _clean_filename, _copy_outputs
from .validation import _build_base, _build_errors, _first_line, _pinpoint_corrupt


def make_report(
    *,
    status: str,
    contract_name: str | None,
    files: list[dict[str, Any]] | None = None,
    totals: dict[str, int] | None = None,
    reject_rate: float = 0.0,
    rejections_by_rule: dict[str, int] | None = None,
    blocking_errors: list[str] | None = None,
    gate_failures: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "status": status,
        "contract": contract_name,
        "files": files or [],
        "totals": totals or {"read": 0, "accepted": 0, "rejected": 0},
        "reject_rate": reject_rate,
        "rejections_by_rule": rejections_by_rule or {},
        "blocking_errors": blocking_errors or [],
        "gate_failures": gate_failures or [],
    }


def blocked_report(errors: list[str], contract_name: str | None = None) -> dict[str, Any]:
    return make_report(
        status="blocked", contract_name=contract_name, blocking_errors=errors
    )


def _file_counts(
    con: duckdb.DuckDBPyConnection, files: list[InputFile]
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    counts = {idx: [0, 0] for idx in range(len(files))}
    cur = con.execute(
        "SELECT b.file_idx, count(*) AS read_count, "
        "count(*) FILTER (WHERE r.file_idx IS NULL) AS accepted_count "
        "FROM _crible_base b "
        "LEFT JOIN _crible_rejected r "
        "ON b.file_idx = r.file_idx AND b.row = r.row "
        "GROUP BY b.file_idx ORDER BY b.file_idx"
    )
    for row in fetchone_rows(cur):
        idx, read_count, accepted_count = int(row[0]), int(row[1]), int(row[2])
        counts[idx] = [read_count, accepted_count]

    file_reports: list[dict[str, Any]] = []
    total_read = total_accepted = 0
    for idx, item in enumerate(files):
        read_count, accepted_count = counts[idx]
        rejected_count = read_count - accepted_count
        total_read += read_count
        total_accepted += accepted_count
        file_reports.append(
            {
                "file": item.relpath,
                "input": str(item.path),
                "read": read_count,
                "accepted": accepted_count,
                "rejected": rejected_count,
            }
        )
    return file_reports, {
        "read": total_read,
        "accepted": total_accepted,
        "rejected": total_read - total_accepted,
    }


def _rule_counts(con: duckdb.DuckDBPyConnection) -> dict[str, int]:
    cur = con.execute(
        "SELECT rule, count(*) FROM _crible_errors GROUP BY rule ORDER BY rule"
    )
    return {str(row[0]): int(row[1]) for row in fetchone_rows(cur)}


def _parquet_name_errors(files: list[InputFile]) -> list[str]:
    seen: dict[str, str] = {}
    errors: list[str] = []
    for item in files:
        name = _clean_filename(item.relpath, parquet=True)
        if name in seen:
            errors.append(
                f"duplicate Parquet output {name!r}: {seen[name]} and {item.relpath}"
            )
        else:
            seen[name] = item.relpath
    return errors


def _validate_options(
    max_reject_rate: float | None, threads: int | None, memory_limit: str
) -> list[str]:
    errors: list[str] = []
    if max_reject_rate is not None and (
        not math.isfinite(max_reject_rate) or not (0.0 <= max_reject_rate <= 1.0)
    ):
        errors.append("--max-reject-rate must be a number between 0 and 1")
    if threads is not None and threads < 1:
        errors.append("--threads must be a positive integer")
    if not isinstance(memory_limit, str) or not memory_limit.strip():
        errors.append("--memory-limit must be a non-empty value")
    return errors


def _gate_failures(
    all_or_nothing: bool,
    max_reject_rate: float | None,
    totals: dict[str, int],
    reject_rate: float,
) -> list[str]:
    failures: list[str] = []
    if all_or_nothing and totals["rejected"] > 0:
        failures.append(f"--all-or-nothing: {totals['rejected']} rejected row(s)")
    if max_reject_rate is not None and reject_rate > max_reject_rate:
        failures.append(
            f"--max-reject-rate {max_reject_rate}: "
            f"reject rate {reject_rate} exceeds threshold"
        )
    return failures


def execute_run(
    *,
    contract_path: str | Path,
    inputs: list[str],
    out_dir: str | Path,
    all_or_nothing: bool = False,
    max_reject_rate: float | None = None,
    threads: int | None = None,
    memory_limit: str = "1GB",
    temp_dir: str | Path | None = None,
    delimiter: str = ",",
    encoding: str = "utf-8",
    parquet: bool = False,
    overwrite: bool = False,
) -> tuple[int, dict[str, Any]]:
    out_path = Path(out_dir)
    if out_path.exists() and not overwrite:
        return 1, blocked_report([f"output directory already exists: {out_path}"])

    option_errors = _validate_options(max_reject_rate, threads, memory_limit)
    if option_errors:
        return 1, blocked_report(option_errors)

    try:
        contract = load_contract(contract_path)
    except ContractError as exc:
        return 1, blocked_report([str(exc)])

    try:
        files, duckdb_encoding = prepare_inputs(
            inputs,
            delimiter=delimiter,
            encoding=encoding,
            expected_columns=contract.column_names,
        )
    except BlockingError as exc:
        return 1, blocked_report(exc.errors, contract.name)

    if parquet:
        name_errors = _parquet_name_errors(files)
        if name_errors:
            return 1, blocked_report(name_errors, contract.name)

    try:
        con = connect(threads=threads, memory_limit=memory_limit, temp_dir=temp_dir)
    except CribleError as exc:
        return 1, blocked_report([str(exc)], contract.name)

    staging: Path | None = None
    published = False
    try:
        try:
            _build_base(
                con,
                contract,
                files,
                delimiter=delimiter,
                duckdb_encoding=duckdb_encoding,
            )
            _build_errors(con, contract)
        except duckdb.Error as exc:
            corrupt = _pinpoint_corrupt(
                con, files, delimiter=delimiter, duckdb_encoding=duckdb_encoding
            )
            if corrupt:
                return 1, blocked_report(corrupt, contract.name)
            return 1, blocked_report([f"DuckDB error: {_first_line(exc)}"], contract.name)

        file_reports, totals = _file_counts(con, files)
        rule_counts = _rule_counts(con)
        reject_rate = (
            totals["rejected"] / totals["read"] if totals["read"] else 0.0
        )

        gate_failures = _gate_failures(
            all_or_nothing, max_reject_rate, totals, reject_rate
        )
        if gate_failures:
            return 2, make_report(
                status="gate_failed",
                contract_name=contract.name,
                files=file_reports,
                totals=totals,
                reject_rate=reject_rate,
                rejections_by_rule=rule_counts,
                gate_failures=gate_failures,
            )

        report = make_report(
            status="ok",
            contract_name=contract.name,
            files=file_reports,
            totals=totals,
            reject_rate=reject_rate,
            rejections_by_rule=rule_counts,
        )

        try:
            parent = out_path.parent
            parent.mkdir(parents=True, exist_ok=True)
            if out_path.exists() and not overwrite:
                return 1, blocked_report(
                    [f"output directory already exists: {out_path}"], contract.name
                )
            staging = Path(
                tempfile.mkdtemp(prefix=f".{out_path.name}.tmp-", dir=str(parent))
            )
            _copy_outputs(
                con, contract, files, file_reports, staging, parquet=parquet
            )
            (staging / "report.json").write_text(
                json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            if out_path.exists() and not overwrite:
                return 1, blocked_report(
                    [f"output directory already exists: {out_path}"], contract.name
                )
            backup: Path | None = None
            if out_path.exists():
                backup = parent / (
                    f".{out_path.name}.old-{os.getpid()}-{secrets.token_hex(4)}"
                )
                os.replace(out_path, backup)
            try:
                os.replace(staging, out_path)
            except OSError:
                if backup is not None and not out_path.exists():
                    os.replace(backup, out_path)
                raise
            if backup is not None:
                if backup.is_dir() and not backup.is_symlink():
                    shutil.rmtree(backup, ignore_errors=True)
                else:
                    backup.unlink(missing_ok=True)
            published = True
        except (duckdb.Error, OSError, CribleError) as exc:
            return 1, blocked_report(
                [f"cannot write outputs: {_first_line(exc)}"], contract.name
            )
        return 0, report
    finally:
        if staging is not None and not published:
            shutil.rmtree(staging, ignore_errors=True)
        con.close()


def run_cli_command(
    *,
    contract_path: str | Path,
    inputs: list[str],
    out_dir: str | Path,
    all_or_nothing: bool = False,
    max_reject_rate: float | None = None,
    threads: int | None = None,
    memory_limit: str = "1GB",
    temp_dir: str | Path | None = None,
    delimiter: str = ",",
    encoding: str = "utf-8",
    parquet: bool = False,
    overwrite: bool = False,
) -> tuple[int, dict[str, Any]]:
    try:
        return execute_run(
            contract_path=contract_path,
            inputs=inputs,
            out_dir=out_dir,
            all_or_nothing=all_or_nothing,
            max_reject_rate=max_reject_rate,
            threads=threads,
            memory_limit=memory_limit,
            temp_dir=temp_dir,
            delimiter=delimiter,
            encoding=encoding,
            parquet=parquet,
            overwrite=overwrite,
        )
    except Exception as exc:  # keep CLI failure structured even on unexpected I/O errors
        return 1, blocked_report([f"unexpected error: {_first_line(exc)}"])
