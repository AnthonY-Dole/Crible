from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

import duckdb

from .contract import Contract
from .engine import choose_prefix, sql_ident, sql_str
from .files import InputFile


def _clean_select(contract: Contract, *, typed: bool) -> str:
    prefix = "t" if typed else "c"
    return ", ".join(
        f"b.{prefix}{i} AS {sql_ident(column.name)}"
        for i, column in enumerate(contract.columns)
    )


def _clean_filename(relpath: str, parquet: bool) -> str:
    return str(Path(relpath).with_suffix(".parquet")) if parquet else relpath


def _copy_clean_files(
    con: duckdb.DuckDBPyConnection,
    contract: Contract,
    files: list[InputFile],
    file_reports: list[dict[str, Any]],
    staging: Path,
    clean_dir: Path,
    *,
    parquet: bool = False,
) -> None:
    clean_select = _clean_select(contract, typed=parquet)
    file_suffix = ".parquet" if parquet else ".csv"
    copy_format = "FORMAT PARQUET" if parquet else (
        "FORMAT CSV, HEADER true, DELIMITER ',', QUOTE '\"', ESCAPE '\"', NULL ''"
    )
    accepted = [int(item["accepted"]) for item in file_reports]
    moved = [False] * len(files)

    active = [idx for idx, count in enumerate(accepted) if count > 0]
    if active:
        parts_dir = staging / ".clean-parts"
        partition_col = choose_prefix(contract.column_names) + "partition"
        original_threads = int(
            con.execute("SELECT current_setting('threads')").fetchone()[0]
        )
        # Each partitioned COPY keeps one writer per file in memory; batch
        # files to stay under --memory-limit with thousands of inputs.
        batch_size = 128
        try:
            # Partitioned COPY writes files in parallel row groups; one thread
            # keeps each file's rows in ORDER BY order.
            con.execute("SET threads=1")
            for start in range(0, len(active), batch_size):
                batch = active[start : start + batch_size]
                if parts_dir.exists():
                    shutil.rmtree(parts_dir)
                in_list = ", ".join(str(idx) for idx in batch)
                copy_options = (
                    f"FORMAT PARQUET, PARTITION_BY ({sql_ident(partition_col)})"
                    if parquet
                    else (
                        f"FORMAT CSV, HEADER true, PARTITION_BY ({sql_ident(partition_col)}), "
                        "DELIMITER ',', QUOTE '\"', ESCAPE '\"', NULL ''"
                    )
                )
                con.execute(
                    f"COPY (SELECT b.file_idx AS {sql_ident(partition_col)}, {clean_select} "
                    f"FROM _crible_base b "
                    f"WHERE b.file_idx IN ({in_list}) AND NOT EXISTS ("
                    f"SELECT 1 FROM _crible_rejected r "
                    f"WHERE r.file_idx = b.file_idx AND r.row = b.row) "
                    f"ORDER BY b.file_idx, b.row) "
                    f"TO {sql_str(str(parts_dir))} "
                    f"({copy_options})"
                )
                for idx in batch:
                    item = files[idx]
                    part_dir = parts_dir / f"{partition_col}={idx}"
                    part_files = (
                        sorted(part_dir.glob(f"*{file_suffix}"))
                        if part_dir.exists()
                        else []
                    )
                    if len(part_files) == 1:
                        clean_path = clean_dir / _clean_filename(item.relpath, parquet)
                        clean_path.parent.mkdir(parents=True, exist_ok=True)
                        os.replace(part_files[0], clean_path)
                        moved[idx] = True
        finally:
            con.execute(f"SET threads={original_threads}")
            shutil.rmtree(parts_dir, ignore_errors=True)

    # Header-only files and unexpected multi-file partitions fall back to a
    # direct per-file COPY.
    for idx, item in enumerate(files):
        if moved[idx]:
            continue
        clean_path = clean_dir / _clean_filename(item.relpath, parquet)
        clean_path.parent.mkdir(parents=True, exist_ok=True)
        if accepted[idx] == 0:
            query = (
                f"SELECT {clean_select} FROM _crible_base b "
                f"WHERE b.file_idx = {idx} AND FALSE"
            )
        else:
            query = (
                f"SELECT {clean_select} FROM _crible_base b "
                f"LEFT JOIN _crible_rejected r "
                f"ON b.file_idx = r.file_idx AND b.row = r.row "
                f"WHERE b.file_idx = {idx} AND r.file_idx IS NULL ORDER BY b.row"
            )
        con.execute(
            f"COPY ({query}) TO {sql_str(str(clean_path))} ({copy_format})"
        )


def _copy_rejected_files(
    con: duckdb.DuckDBPyConnection,
    files: list[InputFile],
    file_reports: list[dict[str, Any]],
    rejected_dir: Path,
) -> None:
    for idx, item in enumerate(files):
        rejected_path = rejected_dir / f"{item.relpath}.jsonl"
        rejected_path.parent.mkdir(parents=True, exist_ok=True)
        if int(file_reports[idx]["rejected"]) == 0:
            rejected_path.touch()
            continue
        con.execute(
            f"COPY (SELECT {sql_str(item.relpath)} AS \"file\", row AS \"row\", "
            f"list(struct_pack(\"column\" := col, \"rule\" := rule, "
            f"\"value\" := val, \"message\" := msg) ORDER BY col_order, rule_order) AS errors "
            f"FROM _crible_errors WHERE file_idx = {idx} "
            f"GROUP BY row ORDER BY row) "
            f"TO {sql_str(str(rejected_path))} (FORMAT JSON)"
        )


def _copy_outputs(
    con: duckdb.DuckDBPyConnection,
    contract: Contract,
    files: list[InputFile],
    file_reports: list[dict[str, Any]],
    staging: Path,
    *,
    parquet: bool = False,
) -> None:
    clean_dir = staging / "clean"
    rejected_dir = staging / "rejected"
    clean_dir.mkdir(parents=True, exist_ok=True)
    rejected_dir.mkdir(parents=True, exist_ok=True)
    _copy_clean_files(
        con, contract, files, file_reports, staging, clean_dir, parquet=parquet
    )
    _copy_rejected_files(con, files, file_reports, rejected_dir)
