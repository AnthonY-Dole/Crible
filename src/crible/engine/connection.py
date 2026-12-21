from __future__ import annotations

import os
import secrets
import tempfile
from pathlib import Path
from typing import Any

import duckdb

from ..errors import CribleError


def fetchone_rows(cursor: Any) -> Any:
    """Yield metadata rows one at a time without loading result sets in Python."""
    while (row := cursor.fetchone()) is not None:
        yield row


# Empty cells are turned into NULL explicitly after reading. A unique sentinel
# is needed as nullstr so DuckDB skips blank lines even in single-column files.
NULL_SENTINEL = "__CRIBLE_NULL_" + secrets.token_hex(8) + "__"


def sql_str(value: Any) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def sql_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def normalize_encoding(encoding: str) -> tuple[str, str]:
    """Return (python encoding for the header pre-check, DuckDB encoding)."""
    key = encoding.strip().lower().replace("_", "-")
    if key in {"utf-8", "utf8", "utf-8-sig", "utf8-sig"}:
        return "utf-8-sig", "utf-8"
    if key in {"latin-1", "latin1", "iso-8859-1", "iso8859-1"}:
        return "latin-1", "latin-1"
    raise CribleError(
        f"unsupported encoding {encoding!r}; supported encodings are utf-8 and latin-1"
    )


def connect(
    *,
    threads: int | None = None,
    memory_limit: str = "1GB",
    temp_dir: str | Path | None = None,
) -> duckdb.DuckDBPyConnection:
    if threads is None:
        threads = os.cpu_count() or 1
    if threads < 1:
        raise CribleError("--threads must be a positive integer")
    if temp_dir is None:
        temp_dir = tempfile.gettempdir()
    temp_path = Path(temp_dir)
    try:
        temp_path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise CribleError(f"cannot create temp directory {temp_path}: {exc}") from exc
    try:
        con = duckdb.connect(
            config={
                "threads": int(threads),
                "memory_limit": memory_limit,
                "temp_directory": str(temp_path),
            }
        )
        con.execute("SET TimeZone='UTC'")
        return con
    except duckdb.Error as exc:
        raise CribleError(f"cannot configure DuckDB: {exc}") from exc
