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


def test_all_or_nothing_and_max_reject_rate(contract, tmp_path):
    src = write_file(tmp_path / "orders.csv", "id,email,amount,status\n1,a@b.co,1,paid\n1,a@b.co,1,paid\n")
    # default publishes
    out = tmp_path / "out-default"
    assert run(contract, [src], out).exit_code == 0
    assert (out / "report.json").exists()

    for extra in (["--all-or-nothing"], ["--max-reject-rate", "0"], ["--max-reject-rate", "0.49"]):
        out = tmp_path / ("out-gate" + str(abs(hash(tuple(extra)))))
        res = run(contract, [src], out, *extra, "--json")
        assert res.exit_code == 2
        payload = json_stdout(res)
        assert payload["status"] == "gate_failed"
        assert payload["totals"] == {"read": 2, "accepted": 1, "rejected": 1}
        assert not out.exists()
        assert not list(tmp_path.glob(f".{out.name}.tmp-*"))

    # Exactly 0.5 passes the gate (strict >).
    out = tmp_path / "out-pass"
    assert run(contract, [src], out, "--max-reject-rate", "0.5").exit_code == 0

    clean = write_file(tmp_path / "clean.csv", "id,email,amount,status\n1,a@b.co,1,paid\n")
    out = tmp_path / "out-aon-clean"
    assert run(contract, [clean], out, "--all-or-nothing").exit_code == 0

    for bad_rate in ("-0.1", "1.1", "nan"):
        out = tmp_path / f"out-bad-{bad_rate}"
        res = run(contract, [clean], out, "--max-reject-rate", bad_rate, "--json")
        assert res.exit_code == 1
        assert json_stdout(res)["status"] == "blocked"
        assert not out.exists()


def test_gate_applies_to_whole_run(contract, tmp_path):
    a = write_file(tmp_path / "a.csv", "id,email,amount,status\n1,a@b.co,1,paid\n")
    b = write_file(tmp_path / "b.csv", "id,email,amount,status\n2,b@c.co,1,paid\n3,c@d.co,1,paid\n3,c@d.co,1,paid\n")
    out = tmp_path / "out"
    res = run(contract, [a, b], out, "--max-reject-rate", "0.2", "--json")
    # 1/4 = 0.25 > 0.2
    assert res.exit_code == 2
    assert json_stdout(res)["status"] == "gate_failed"
    assert not out.exists()


def test_out_dir_existing_refused_even_empty(contract, tmp_path):
    src = write_file(tmp_path / "orders.csv", "id,email,amount,status\n1,a@b.co,1,paid\n")
    out = tmp_path / "out"
    out.mkdir()
    sentinel = out / "keep.txt"
    sentinel.write_text("keep")
    res = run(contract, [src], out, "--json")
    assert res.exit_code == 1
    assert json_stdout(res)["status"] == "blocked"
    assert sentinel.read_text() == "keep"
    assert not (out / "report.json").exists()
    assert not list(tmp_path.glob(".out.tmp-*"))


def test_blocked_invalid_contract_and_bad_directory(contract, tmp_path):
    src = write_file(tmp_path / "orders.csv", "id,email,amount,status\n1,a@b.co,1,paid\n")
    bad = tmp_path / "bad.yaml"
    bad.write_text("name: x\ncolumns: []\n")
    out = tmp_path / "out"
    res = run(bad, [src], out, "--json")
    assert res.exit_code == 1
    assert json_stdout(res)["status"] == "blocked"
    assert not out.exists()

    missing = tmp_path / "missing.csv"
    res = run(contract, [missing], tmp_path / "out2", "--json")
    assert res.exit_code == 1
    assert json_stdout(res)["status"] == "blocked"
    assert not (tmp_path / "out2").exists()


def test_compact_contract_format_works_end_to_end(tmp_path):
    compact = tmp_path / "compact.yaml"
    compact.write_text(
        r"""name: orders
columns:
  id: [integer, not_null, unique]
  email: [string, not_null, {regex: "^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$"}]
  amount: [number, {min: 0}]
  status: [string, {in: [paid, pending, refunded]}]
""",
        encoding="utf-8",
    )
    src = write_file(
        tmp_path / "orders.csv",
        "status,id,amount,email\npaid,1,12.5,a@b.co\nunknown,2,-1,bad\n",
    )
    out = tmp_path / "out"
    result = run(compact, [src], out, "--json")
    assert result.exit_code == 0, result.stdout
    report = json_stdout(result)
    assert report["totals"] == {"read": 2, "accepted": 1, "rejected": 1}
    assert (out / "clean" / "orders.csv").read_text() == (
        "id,email,amount,status\n1,a@b.co,12.5,paid\n"
    )
    errors = read_jsonl(out / "rejected" / "orders.csv.jsonl")
    assert [(e["column"], e["rule"]) for e in errors[0]["errors"]] == [
        ("email", "regex"),
        ("amount", "min"),
        ("status", "in"),
    ]


def test_nested_out_dir_parent_is_created_and_staging_renamed(contract, tmp_path):
    src = write_file(tmp_path / "orders.csv", "id,email,amount,status\n1,a@b.co,1,paid\n")
    out = tmp_path / "nested" / "out"
    result = run(contract, [src], out, "--json")
    assert result.exit_code == 0, result.stdout
    assert json_stdout(result)["status"] == "ok"
    assert (out / "clean" / "orders.csv").exists()
    assert not list(out.parent.glob(".out.tmp-*"))


def test_report_json_and_human_output(contract, tmp_path):
    src = write_file(tmp_path / "orders.csv", "id,email,amount,status\n1,a@b.co,1,paid\n")
    out = tmp_path / "out"
    res = run(contract, [src], out, "--json")
    assert res.exit_code == 0
    assert res.stdout.strip().startswith("{")
    payload = json.loads(res.stdout)
    assert payload["status"] == "ok"
    assert json.loads((out / "report.json").read_text()) == payload
    assert set(payload) >= {"status", "files", "totals", "rejections_by_rule", "blocking_errors"}


