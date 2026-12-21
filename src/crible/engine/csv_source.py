from __future__ import annotations

from typing import Any

from .connection import NULL_SENTINEL, sql_ident, sql_str


def choose_prefix(names: list[str]) -> str:
    """Pick an internal identifier prefix that cannot collide with user columns."""
    prefix = "__crible_"
    while any(name.startswith(prefix) for name in names):
        prefix += "_"
    return prefix


def _raw_columns(alias: str, names: list[str]) -> str:
    return ", ".join(
        f"NULLIF({alias}.{sql_ident(name)}, '') AS c{i}"
        for i, name in enumerate(names)
    )


def read_csv_call(
    paths: list[str],
    header: list[str],
    *,
    delimiter: str,
    duckdb_encoding: str,
    skip: int = 0,
    filename_column: str | None = None,
    parallel: bool = True,
) -> str:
    """Build a strict read_csv table expression with explicit VARCHAR columns."""
    column_map = ", ".join(f"{sql_str(name)}: 'VARCHAR'" for name in header)
    options = (
        f"columns={{{column_map}}}, header=true, auto_detect=false, skip={skip}, "
        f"delim={sql_str(delimiter)}, quote='\"', escape='\"', "
        f"nullstr={sql_str(NULL_SENTINEL)}, allow_quoted_nulls=false, "
        f"parallel={'true' if parallel else 'false'}, strict_mode=true, "
        f"ignore_errors=false, null_padding=false, "
        f"encoding={sql_str(duckdb_encoding)}"
    )
    if filename_column is not None:
        options += f", filename={sql_str(filename_column)}"
    path_list = ", ".join(sql_str(path) for path in paths)
    return f"read_csv([{path_list}], {options})"


def source_rows_sql(
    files: list[Any],
    columns: list[str],
    *,
    delimiter: str,
    duckdb_encoding: str,
    prefix: str,
    with_row_number: bool,
    parallel: bool = False,
) -> str:
    """Build SQL returning one row per input data row.

    Files sharing the same header order and leading blank lines are read in one
    strict scan. Parallel scans validate corruption; non-parallel scans give a
    deterministic file order used for row numbering.
    """
    groups: dict[tuple[tuple[str, ...], int], list[Any]] = {}
    for item in files:
        key = (tuple(item.header), int(item.leading_blank_lines))
        groups.setdefault(key, []).append(item)

    index_by_path = {str(item.path): idx for idx, item in enumerate(files)}
    src_alias = prefix + "src"
    seq_alias = prefix + "seq"
    file_idx_alias = prefix + "file_idx"
    raw_columns = ", ".join(f"c{i}" for i in range(len(columns)))

    branches: list[str] = []
    for (header, skipped), group in groups.items():
        paths = [str(item.path) for item in group]
        if len(paths) == 1:
            idx = index_by_path[paths[0]]
            read = read_csv_call(
                paths,
                list(header),
                delimiter=delimiter,
                duckdb_encoding=duckdb_encoding,
                skip=skipped,
                parallel=parallel,
            )
            branches.append(
                f"SELECT {idx} AS {file_idx_alias}, "
                f"row_number() OVER () AS {seq_alias}, {_raw_columns('r', columns)} "
                f"FROM {read} AS r"
            )
            continue

        read = read_csv_call(
            paths,
            list(header),
            delimiter=delimiter,
            duckdb_encoding=duckdb_encoding,
            skip=skipped,
            filename_column=src_alias,
            parallel=parallel,
        )
        values = ", ".join(f"({sql_str(path)}, {index_by_path[path]})" for path in paths)
        branches.append(
            f"SELECT m.idx AS {file_idx_alias}, s.{seq_alias} AS {seq_alias}, "
            f"{_raw_columns('s', columns)} "
            f"FROM (SELECT row_number() OVER () AS {seq_alias}, * FROM {read} AS raw_read) AS s "
            f"JOIN (VALUES {values}) AS m(src, idx) "
            f"ON s.{sql_ident(src_alias)} = m.src"
        )

    union = " UNION ALL ".join(branches)
    if not with_row_number:
        return (
            f"SELECT {file_idx_alias} AS file_idx, {seq_alias} AS seq, "
            f"{raw_columns} FROM ({union}) AS _u"
        )
    return (
        f"SELECT {file_idx_alias} AS file_idx, "
        f"row_number() OVER (PARTITION BY {file_idx_alias} ORDER BY {seq_alias}) AS row, "
        f"{raw_columns} FROM ({union}) AS _u"
    )
