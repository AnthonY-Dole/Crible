from __future__ import annotations

import csv
import glob
import os
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from .engine import normalize_encoding
from .errors import BlockingError, CribleError


@dataclass(frozen=True)
class InputFile:
    path: Path
    relpath: str
    header: list[str]
    leading_blank_lines: int = 0


def _input_base(patterns: list[str]) -> Path:
    roots: list[Path] = []
    for pattern in patterns:
        path = Path(pattern)
        if glob.has_magic(pattern):
            parts: list[str] = []
            for part in path.parts:
                if glob.has_magic(part):
                    break
                parts.append(part)
            roots.append((Path(*parts) if parts else Path(".")).resolve())
        else:
            roots.append(path.resolve().parent)
    return Path(os.path.commonpath([str(root) for root in roots]))


def _relative_inputs(patterns: list[str], paths: list[Path]) -> list[str]:
    if not paths:
        return []
    base = _input_base(patterns)
    return [
        path.relative_to(base).as_posix() if path.is_relative_to(base) else path.name
        for path in paths
    ]


def resolve_inputs(patterns: list[str]) -> list[Path]:
    errors: list[str] = []
    files: list[Path] = []
    for pattern in patterns:
        if glob.has_magic(pattern):
            matches = sorted(
                Path(p) for p in glob.glob(pattern, recursive=True) if Path(p).is_file()
            )
            if not matches:
                errors.append(f"input pattern matched no files: {pattern}")
            files.extend(matches)
        else:
            path = Path(pattern)
            if not path.exists():
                errors.append(f"input file not found: {pattern}")
            elif not path.is_file():
                errors.append(f"input is not a regular file: {pattern}")
            else:
                files.append(path)

    if not files and not errors:
        errors.append("no input files")

    resolved = [path.resolve() for path in files]
    counts = Counter(resolved)
    for path, count in sorted(counts.items()):
        if count > 1:
            errors.append(f"duplicate input file: {path}")

    if errors:
        raise BlockingError(errors)
    return resolved


def read_header(
    path: Path, python_encoding: str, delimiter: str
) -> tuple[list[str], int]:
    try:
        with path.open("r", encoding=python_encoding, newline="") as handle:
            reader = csv.reader(
                handle,
                delimiter=delimiter,
                quotechar='"',
                doublequote=True,
                strict=True,
            )
            skipped = 0
            for row in reader:
                if row:
                    return row, skipped
                skipped += 1
    except UnicodeDecodeError as exc:
        raise ValueError(f"invalid {python_encoding} encoding: {exc}") from exc
    except csv.Error as exc:
        raise ValueError(f"CSV header parsing error: {exc}") from exc
    except OSError as exc:
        raise ValueError(f"cannot read input: {exc}") from exc
    raise ValueError("empty file or missing header")


def prepare_inputs(
    patterns: list[str],
    *,
    delimiter: str = ",",
    encoding: str = "utf-8",
    expected_columns: list[str] | None = None,
    require_same_header_order: bool = False,
    require_same_header_set: bool = False,
) -> tuple[list[InputFile], str]:
    """Resolve inputs, pre-check headers in Python, return files and DuckDB encoding."""
    if len(delimiter) != 1 or delimiter in "\r\n":
        raise BlockingError("--delimiter must be a single character (not a newline)")
    try:
        python_encoding, duckdb_encoding = normalize_encoding(encoding)
    except CribleError as exc:
        raise BlockingError(str(exc)) from exc

    paths = resolve_inputs(patterns)
    errors: list[str] = []
    files: list[InputFile] = []
    relpaths = _relative_inputs(patterns, paths)
    for path, relpath in zip(paths, relpaths):
        try:
            header, skipped = read_header(path, python_encoding, delimiter)
        except ValueError as exc:
            errors.append(f"{relpath}: {exc}")
            continue
        files.append(
            InputFile(
                path=path,
                relpath=relpath,
                header=header,
                leading_blank_lines=skipped,
            )
        )

    if errors:
        raise BlockingError(errors)

    for item in files:
        seen: set[str] = set()
        duplicates: list[str] = []
        for name in item.header:
            if not name.strip():
                errors.append(f"{item.relpath}: header contains an empty column name")
                break
            if name in seen and name not in duplicates:
                duplicates.append(name)
            seen.add(name)
        else:
            if duplicates:
                errors.append(
                    f"{item.relpath}: duplicate header columns: {', '.join(duplicates)}"
                )

    if expected_columns is not None:
        expected = set(expected_columns)
        for item in files:
            seen = set(item.header)
            missing = sorted(expected - seen)
            extra = sorted(seen - expected)
            if missing or extra:
                problems: list[str] = []
                if missing:
                    problems.append(f"missing columns: {', '.join(missing)}")
                if extra:
                    problems.append(f"extra columns: {', '.join(extra)}")
                errors.append(
                    f"{item.relpath}: schema mismatch: {'; '.join(problems)}"
                )

    if files and require_same_header_order:
        first = files[0]
        for item in files[1:]:
            if item.header != first.header:
                errors.append(
                    f"{item.relpath}: header does not match {first.relpath}"
                )

    if files and require_same_header_set:
        first = files[0]
        for item in files[1:]:
            if set(item.header) != set(first.header):
                errors.append(
                    f"{item.relpath}: header does not match {first.relpath}"
                )

    if errors:
        raise BlockingError(errors)
    return files, duckdb_encoding
