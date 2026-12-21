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


def test_run_valid_csv_preserves_raw_values_and_contract_order(contract, tmp_path):
    src = write_file(
        tmp_path / "orders.csv",
        'status,amount,id,email\n'
        'paid,001.50,001,alice@example.com\n'
        'pending,0,+2,bob@example.com\n',
    )
    out = tmp_path / "out"
    result = run(contract, ["data/*.csv".replace("data/*.csv", str(tmp_path / "nope*.csv"))], out)
    assert result.exit_code == 1
    assert not out.exists()

    out2 = tmp_path / "out2"
    result = run(contract, [src], out2)
    assert result.exit_code == 0, result.stdout
    clean, rejected, report_path = out_paths(out2)
    assert clean.read_text(encoding="utf-8") == (
        "id,email,amount,status\n"
        "001,alice@example.com,001.50,paid\n"
        "+2,bob@example.com,0,pending\n"
    )
    assert rejected.exists() and rejected.read_text() == ""
    report = json.loads(report_path.read_text())
    assert report["status"] == "ok"
    assert report["totals"] == {"read": 2, "accepted": 2, "rejected": 0}
    assert report["reject_rate"] == 0.0
    assert report["blocking_errors"] == []
    assert report["files"][0]["file"] == "orders.csv"
    assert report["files"][0]["read"] == 2
    assert not list(tmp_path.glob(".out2.tmp-*"))


def test_quotes_embedded_newlines_and_strings_preserved(tmp_path):
    contract = tmp_path / "notes.yaml"
    contract.write_text(
        "name: notes\ncolumns:\n  - name: id\n    type: integer\n  - name: note\n    type: string\n"
    )
    src = write_file(
        tmp_path / "notes.csv",
        'id,note\n'
        '1,"pa""id"\n'
        '2,"multi\nline"\n'
        '3,  spaced  \n',
    )
    out = tmp_path / "out"
    result = run(contract, [src], out)
    assert result.exit_code == 0, result.stdout
    clean = out / "clean" / "notes.csv"
    rejected = out / "rejected" / "notes.csv.jsonl"
    assert read_jsonl(rejected) == []
    assert clean.read_text(encoding="utf-8") == (
        'id,note\n'
        '1,"pa""id"\n'
        '2,"multi\nline"\n'
        '3,  spaced  \n'
    )


def test_header_only_file_is_valid(contract, tmp_path):
    src = write_file(tmp_path / "orders.csv", "status,email,id,amount\n")
    out = tmp_path / "out"
    result = run(contract, [src], out)
    assert result.exit_code == 0
    clean, rejected, report_path = out_paths(out)
    assert clean.read_text() == "id,email,amount,status\n"
    assert rejected.read_text() == ""
    report = json.loads(report_path.read_text())
    assert report["status"] == "ok"
    assert report["totals"] == {"read": 0, "accepted": 0, "rejected": 0}


def test_blank_lines_before_header_are_ignored(contract, tmp_path):
    src = write_file(
        tmp_path / "orders.csv",
        "\n\nid,email,amount,status\n1,a@b.co,1,paid\n",
    )
    out = tmp_path / "out"
    result = run(contract, [src], out)
    assert result.exit_code == 0, result.stdout
    clean, rejected, report_path = out_paths(out)
    assert clean.read_text() == "id,email,amount,status\n1,a@b.co,1,paid\n"
    assert read_jsonl(rejected) == []
    assert json.loads(report_path.read_text())["totals"]["read"] == 1


def test_blank_lines_are_ignored_and_row_numbers_are_data_rows(contract, tmp_path):
    src = write_file(
        tmp_path / "orders.csv",
        "id,email,amount,status\n"
        "\n"
        "1,a@b.co,1,paid\n"
        "\n"
        "bad,b@c.co,-1,nope\n"
        "\n",
    )
    out = tmp_path / "out"
    assert run(contract, [src], out).exit_code == 0
    rej = read_jsonl(out / "rejected" / "orders.csv.jsonl")
    assert rej[0]["row"] == 2
    errors = rej[0]["errors"]
    assert {(e["column"], e["rule"]) for e in errors} == {
        ("id", "type"),
        ("amount", "min"),
        ("status", "in"),
    }


