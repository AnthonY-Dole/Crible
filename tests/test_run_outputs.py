import json
import os
from pathlib import Path

import pytest

from conftest import (
    REFERENCE_CONTRACT,
    csv_field,
    invoke,
    json_stdout,
    read_jsonl,
    run,
    write_file,
)


def out_paths(out):
    return out / "clean" / "orders.csv", out / "rejected" / "orders.csv.jsonl", out / "report.json"


def test_partitioned_clean_copy_preserves_order_past_row_group_boundary(tmp_path):
    contract = write_file(
        tmp_path / "big.yaml",
        "name: big\ncolumns:\n  id: [integer, unique]\n",
    )
    rows = 130_000
    src = write_file(tmp_path / "big.csv", "id\n" + "\n".join(map(str, range(rows))) + "\n")
    out = tmp_path / "out"
    result = run(contract, [src], out, "--threads", "4", "--json")
    assert result.exit_code == 0, result.stdout
    assert json_stdout(result)["totals"] == {"read": rows, "accepted": rows, "rejected": 0}
    lines = (out / "clean" / "big.csv").read_text().splitlines()
    assert lines == ["id", *map(str, range(rows))]


def test_partitioned_clean_copy_avoids_internal_column_name_collisions(tmp_path):
    contract = write_file(
        tmp_path / "names.yaml",
        "name: names\ncolumns:\n"
        "  file_idx: integer\n"
        "  __crible_partition: string\n"
        "  __crible_file_idx: integer\n",
    )
    src = write_file(
        tmp_path / "names.csv",
        "__crible_partition,__crible_file_idx,file_idx\n"
        "hello,2,1\n"
        "world,4,3\n",
    )
    out = tmp_path / "out"
    result = run(contract, [src], out, "--json")
    assert result.exit_code == 0, result.stdout
    assert (out / "clean" / "names.csv").read_text() == (
        "file_idx,__crible_partition,__crible_file_idx\n"
        "1,hello,2\n"
        "3,world,4\n"
    )


def test_all_rejected_and_zero_rejected_outputs(tmp_path):
    contract = write_file(
        tmp_path / "ids.yaml", "name: ids\ncolumns:\n  id: [integer, not_null]\n"
    )
    bad = write_file(tmp_path / "allbad.csv", "id\nx\ny\n")
    good = write_file(tmp_path / "good.csv", "id\n1\n2\n")
    out = tmp_path / "out"
    result = run(contract, [bad, good], out, "--json")
    assert result.exit_code == 0, result.stdout
    report = json_stdout(result)
    assert report["totals"] == {"read": 4, "accepted": 2, "rejected": 2}
    assert (out / "clean" / "allbad.csv").read_text() == "id\n"
    assert (out / "clean" / "good.csv").read_text() == "id\n1\n2\n"
    rejected = read_jsonl(out / "rejected" / "allbad.csv.jsonl")
    assert [row["row"] for row in rejected] == [1, 2]
    empty = out / "rejected" / "good.csv.jsonl"
    assert empty.exists() and empty.stat().st_size == 0


def test_partitioned_clean_copy_batches_many_files(tmp_path):
    contract = write_file(
        tmp_path / "ids.yaml", "name: ids\ncolumns:\n  id: [integer, unique]\n"
    )
    files = []
    for i in range(131):
        files.append(write_file(tmp_path / "in" / f"f{i:03}.csv", f"id\n{i}\n"))
    out = tmp_path / "out"
    args = ["run", "--contract", contract, "--out-dir", out, "--threads", "2", "--json"]
    for path in files:
        args += ["--input", path]
    result = invoke(*args)
    assert result.exit_code == 0, result.stdout
    assert json_stdout(result)["totals"] == {"read": 131, "accepted": 131, "rejected": 0}
    for i, path in enumerate(files):
        assert (out / "clean" / path.name).read_text() == f"id\n{i}\n"


def test_nested_input_tree_is_preserved_in_outputs(tmp_path):
    contract = write_file(
        tmp_path / "ids.yaml", "name: ids\ncolumns:\n  id: [integer, not_null]\n"
    )
    data = tmp_path / "data"
    write_file(data / "root.csv", "id\n1\nx\n")
    write_file(data / "nested" / "sub" / "child.csv", "id\n2\ny\n")
    out = tmp_path / "out"
    result = run(contract, [str(data / "**" / "*.csv")], out, "--json")
    assert result.exit_code == 0, result.stdout
    assert (out / "clean" / "root.csv").read_text() == "id\n1\n"
    assert (out / "clean" / "nested" / "sub" / "child.csv").read_text() == "id\n2\n"
    root_rejected = read_jsonl(out / "rejected" / "root.csv.jsonl")
    child_rejected = read_jsonl(out / "rejected" / "nested" / "sub" / "child.csv.jsonl")
    assert [row["file"] for row in root_rejected] == ["root.csv"]
    assert [row["file"] for row in child_rejected] == ["nested/sub/child.csv"]
    report = json_stdout(result)
    assert {item["file"] for item in report["files"]} == {
        "root.csv",
        "nested/sub/child.csv",
    }


def test_overwrite_replaces_existing_output_directory(tmp_path):
    contract = write_file(
        tmp_path / "ids.yaml", "name: ids\ncolumns:\n  id: [integer]\n"
    )
    src = write_file(tmp_path / "ids.csv", "id\n7\n")
    out = tmp_path / "out"
    out.mkdir()
    (out / "stale.txt").write_text("old")
    result = run(contract, [src], out, "--overwrite", "--json")
    assert result.exit_code == 0, result.stdout
    assert not (out / "stale.txt").exists()
    assert (out / "clean" / "ids.csv").read_text() == "id\n7\n"
    assert json.loads((out / "report.json").read_text())["totals"]["accepted"] == 1
    assert not list(tmp_path.glob(".out.old-*"))


def test_overwrite_keeps_existing_output_on_gate_failure(tmp_path):
    contract = write_file(
        tmp_path / "ids.yaml", "name: ids\ncolumns:\n  id: [integer, not_null]\n"
    )
    src = write_file(tmp_path / "ids.csv", "id\nx\n")
    out = tmp_path / "out"
    out.mkdir()
    sentinel = out / "keep.txt"
    sentinel.write_text("keep")
    result = run(
        contract, [src], out, "--overwrite", "--all-or-nothing", "--json"
    )
    assert result.exit_code == 2
    assert sentinel.read_text() == "keep"
    assert not (out / "report.json").exists()
