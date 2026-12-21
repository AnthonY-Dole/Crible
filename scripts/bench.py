#!/usr/bin/env python3
"""Generate a synthetic multi-file dataset and benchmark `crible run`.

By default: 10,000 small files (5 rows each), 3 large files (20,000 rows each).
Measures wall-clock time and peak RSS of the crible subprocess.
"""

from __future__ import annotations

import argparse
import json
import os
import resource
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

CONTRACT = """name: bench_orders
columns:
  - name: id
    type: integer
    rules:
      - not_null
      - unique
  - name: email
    type: string
    rules:
      - not_null
      - regex: "^[^@\\\\s]+@[^@\\\\s]+\\\\.[^@\\\\s]+$"
  - name: amount
    type: number
    rules:
      - min: 0
  - name: status
    type: string
    rules:
      - in: [paid, pending, refunded]
"""


def write_rows(path: Path, start_id: int, count: int) -> None:
    statuses = ("paid", "pending", "refunded")
    lines = ["id,email,amount,status\n"]
    for offset in range(count):
        row_id = start_id + offset
        # Sprinkle a few rejected rows so both output paths are exercised.
        if offset > 0 and offset % 1000 == 0:
            lines.append(f"{row_id},not-an-email,-5,bogus\n")
        else:
            lines.append(
                f"{row_id},user{row_id}@example.com,\"{(row_id % 500) / 10:.2f}\","
                f"{statuses[row_id % 3]}\n"
            )
    path.write_text("".join(lines), encoding="utf-8")


def generate(data_dir: Path, args: argparse.Namespace) -> int:
    small_dir = data_dir / "small"
    large_dir = data_dir / "large"
    small_dir.mkdir(parents=True)
    large_dir.mkdir(parents=True)

    next_id = 1
    for i in range(args.small_files):
        write_rows(small_dir / f"small_{i:05d}.csv", next_id, args.rows_per_small)
        next_id += args.rows_per_small
    for i in range(args.large_files):
        write_rows(large_dir / f"large_{i:03d}.csv", next_id, args.rows_per_large)
        next_id += args.rows_per_large
    return next_id - 1


def peak_rss_mib() -> float:
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    # ru_maxrss is KiB on Linux, bytes on macOS.
    divisor = 1024 * 1024 if sys.platform == "darwin" else 1024
    return usage.ru_maxrss / divisor


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--small-files", type=int, default=10000)
    parser.add_argument("--large-files", type=int, default=3)
    parser.add_argument("--rows-per-small", type=int, default=5)
    parser.add_argument("--rows-per-large", type=int, default=20000)
    parser.add_argument("--threads", type=int, default=None)
    parser.add_argument("--memory-limit", default="1GB")
    parser.add_argument("--temp-dir", type=Path, default=None)
    parser.add_argument(
        "--workdir",
        type=Path,
        default=None,
        help="Use this directory (must not contain an existing out/ directory).",
    )
    parser.add_argument(
        "--keep",
        action="store_true",
        help="Keep the generated files (default workdir is deleted).",
    )
    args = parser.parse_args()

    for name in ("small_files", "large_files", "rows_per_small", "rows_per_large"):
        if getattr(args, name) < 0:
            parser.error(f"--{name.replace('_', '-')} must be >= 0")
    if args.small_files + args.large_files == 0:
        parser.error("at least one input file is required")

    explicit_workdir = args.workdir is not None
    if explicit_workdir:
        work = args.workdir
        work.mkdir(parents=True, exist_ok=True)
        out_dir = work / "out"
        if out_dir.exists():
            print(f"error: {out_dir} already exists", file=sys.stderr)
            return 1
    else:
        work = Path(tempfile.mkdtemp(prefix="crible-bench-"))
        out_dir = work / "out"

    data_dir = work / "data"
    if data_dir.exists():
        shutil.rmtree(data_dir)

    started = time.perf_counter()
    try:
        rows = generate(data_dir, args)
        generated_in = time.perf_counter() - started
        contract_path = work / "contract.yaml"
        contract_path.write_text(CONTRACT, encoding="utf-8")

        command = [
            sys.executable,
            "-m",
            "crible",
            "run",
            "--contract",
            str(contract_path),
            "--out-dir",
            str(out_dir),
            "--json",
        ]
        if args.small_files:
            command += ["--input", str(data_dir / "small" / "*.csv")]
        if args.large_files:
            command += ["--input", str(data_dir / "large" / "*.csv")]
        command += ["--memory-limit", args.memory_limit]
        if args.threads is not None:
            command += ["--threads", str(args.threads)]
        if args.temp_dir is not None:
            command += ["--temp-dir", str(args.temp_dir)]

        run_started = time.perf_counter()
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            check=False,
        )
        elapsed = time.perf_counter() - run_started
        rss_mib = peak_rss_mib()

        if completed.returncode != 0:
            print(
                f"crible exited with code {completed.returncode}",
                file=sys.stderr,
            )
            if completed.stdout:
                print(completed.stdout, file=sys.stderr)
            if completed.stderr:
                print(completed.stderr, file=sys.stderr)
            return 1

        report = json.loads(completed.stdout)
        totals = report["totals"]
        rate = totals["read"] / elapsed if elapsed > 0 else 0.0
        print(f"workdir: {work}")
        print(f"generated: {args.small_files + args.large_files} files, {rows} rows in {generated_in:.2f}s")
        print(f"run time: {elapsed:.3f}s ({rate:,.0f} rows/s)")
        print(f"peak RSS (child): {rss_mib:.1f} MiB")
        print(
            f"rows: read={totals['read']} accepted={totals['accepted']} "
            f"rejected={totals['rejected']}"
        )
        return 0
    finally:
        if not args.keep and not explicit_workdir:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
