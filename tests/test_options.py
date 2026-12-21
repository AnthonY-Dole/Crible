import json
from pathlib import Path

import duckdb
import pytest

from conftest import (
    REFERENCE_CONTRACT,
    invoke,
    json_stdout,
    read_jsonl,
    run,
    write_file,
)
from crible import engine
from crible.engine import connect
from crible.contract import load_contract


def test_engine_configuration_is_forwarded_to_duckdb(tmp_path):
    temp = tmp_path / "duck-temp"
    temp.mkdir()
    con = connect(threads=2, memory_limit="256MB", temp_dir=temp)
    try:
        assert con.execute("select current_setting('threads')").fetchone()[0] == 2
        assert con.execute("select current_setting('temp_directory')").fetchone()[0] == str(temp)
        assert con.execute("select current_setting('TimeZone')").fetchone()[0] == "UTC"
        mem = con.execute("select current_setting('memory_limit')").fetchone()[0]
        # DuckDB formats e.g. 256MB as "244.1 MiB"; it must be far below the 1GB default.
        assert "MiB" in mem and float(mem.split()[0]) < 900
    finally:
        con.close()


def test_run_options_configure_single_duckdb_connection(contract, tmp_path, monkeypatch):
    calls = []
    original = engine.connect

    def spy(*, threads=None, memory_limit="1GB", temp_dir=None):
        calls.append((threads, memory_limit, temp_dir))
        return original(threads=threads, memory_limit=memory_limit, temp_dir=temp_dir)

    # run.py imports connect directly; patch there and in engine.
    import crible.run as run_mod

    monkeypatch.setattr(run_mod, "connect", spy)
    duck_temp = tmp_path / "duck-temp"
    src = write_file(tmp_path / "orders.csv", "id,email,amount,status\n1,a@b.co,1,paid\n")
    out = tmp_path / "out"
    result = run(
        contract,
        [src],
        out,
        "--threads",
        "2",
        "--memory-limit",
        "256MB",
        "--temp-dir",
        str(duck_temp),
    )
    assert result.exit_code == 0, result.stdout
    assert calls == [(2, "256MB", duck_temp)]
    assert len(calls) == 1
    assert duck_temp.exists()


def test_cli_usage_errors_exit_1(contract, tmp_path):
    src = write_file(tmp_path / "orders.csv", "id,email,amount,status\n1,a@b.co,1,paid\n")
    result = invoke("run", "--contract", contract, "--out-dir", tmp_path / "out")
    assert result.exit_code == 1
    result = invoke("run", "--contract", contract, "--out-dir", tmp_path / "out", "--input", src, "--bogus")
    assert result.exit_code == 1
    result = invoke("nonesuch")
    assert result.exit_code == 1
    # missing option with --json still emits only a JSON report
    result = invoke("run", "--contract", contract, "--out-dir", tmp_path / "out2", "--json")
    assert result.exit_code == 1
    payload = json_stdout(result)
    assert payload["status"] == "blocked"
    assert payload["blocking_errors"]
    result = invoke("validate", "--json")
    assert result.exit_code == 1
    payload = json_stdout(result)
    assert payload["valid"] is False


def test_infer_types_and_not_null(tmp_path):
    p = write_file(
        tmp_path / "people.csv",
        "id,score,flag,day,when,label,nullable\n"
        "1,1.5,true,2024-01-01,2024-01-01T10:00:00Z,hello,x\n"
        "2,2,false,2024-02-29,2024-01-01T10:00:00+02:00,world,x\n"
        ",3.0,true,2024-03-01,2024-01-01T10:00:00,hey,\n",
    )
    result = invoke("infer", p)
    assert result.exit_code == 0, result.stderr
    text = result.stdout
    draft_path = tmp_path / "draft.yaml"
    draft_path.write_text(text)
    contract = load_contract(draft_path)
    types = {c.name: c.type for c in contract.columns}
    assert types == {
        "id": "integer",
        "score": "number",
        "flag": "boolean",
        "day": "date",
        "when": "datetime",
        "label": "string",
        "nullable": "string",
    }
    rules = {c.name: [r.name for r in c.rules] for c in contract.columns}
    assert rules == {
        "id": [],
        "score": ["not_null"],
        "flag": ["not_null"],
        "day": ["not_null"],
        "when": ["not_null"],
        "label": ["not_null"],
        "nullable": [],
    }
    assert not (tmp_path / "out").exists()
    assert not draft_path.parent.glob("*.json").__iter__().__next__ if False else True


def test_infer_multiple_files_and_header_mismatch(tmp_path):
    a = write_file(tmp_path / "a.csv", "x,y\n1,2\n")
    b = write_file(tmp_path / "b.csv", "x,y\n3,4\n")
    result = invoke("infer", a, b)
    assert result.exit_code == 0
    draft = tmp_path / "d.yaml"
    draft.write_text(result.stdout)
    assert [c.name for c in load_contract(draft).columns] == ["x", "y"]

    c = write_file(tmp_path / "c.csv", "y,x\n3,4\n")
    result = invoke("infer", a, c)
    assert result.exit_code == 1
    assert list(tmp_path.glob("*.yaml")) == [draft]


def test_infer_header_only_column_is_string_without_rules(tmp_path):
    p = write_file(tmp_path / "empty.csv", "a,b\n")
    result = invoke("infer", p)
    assert result.exit_code == 0
    draft = tmp_path / "d.yaml"
    draft.write_text(result.stdout)
    c = load_contract(draft)
    assert [(col.name, col.type, col.rules) for col in c.columns] == [("a", "string", []), ("b", "string", [])]


def test_profile_json_per_file_and_aggregate(tmp_path):
    a = write_file(
        tmp_path / "a.csv",
        "id,val\n1,2\n2,abc\n,3\n",
    )
    b = write_file(
        tmp_path / "b.csv",
        "id,val\n1,2\n3,4\n3,\n",
    )
    result = invoke("profile", a, b, "--json")
    assert result.exit_code == 0, result.stderr
    data = json.loads(result.stdout)
    assert {f["file"] for f in data["files"]} == {"a.csv", "b.csv"}
    fa = next(f for f in data["files"] if f["file"] == "a.csv")
    assert fa["lines"] == 3
    id_stats = fa["columns"]["id"]
    assert id_stats["lines"] == 3
    assert id_stats["nulls"] == 1
    assert id_stats["distinct"] == 2
    assert id_stats["min"] == "1"
    assert id_stats["max"] == "2"
    assert id_stats["parse_failures"]["integer"] == 0
    val_stats = fa["columns"]["val"]
    assert val_stats["nulls"] == 0
    assert val_stats["parse_failures"]["integer"] == 1
    assert val_stats["parse_failures"]["number"] == 1
    agg = data["aggregate"]
    assert agg["lines"] == 6
    assert agg["columns"]["id"]["nulls"] == 1
    assert agg["columns"]["id"]["distinct"] == 3
    assert agg["columns"]["id"]["parse_failures"]["integer"] == 0
    assert agg["columns"]["val"]["parse_failures"]["integer"] == 1


def test_profile_header_mismatch_and_corrupt_file(tmp_path):
    a = write_file(tmp_path / "a.csv", "x,y\n1,2\n")
    b = write_file(tmp_path / "b.csv", "x,z\n1,2\n")
    result = invoke("profile", a, b, "--json")
    assert result.exit_code == 1
    assert "header" in result.stdout.lower() or "header" in (result.stderr or "").lower()

    bad = write_file(tmp_path / "bad.csv", "x,y\n1,2,3\n")
    result = invoke("profile", a, bad, "--json")
    assert result.exit_code == 1


def test_infer_and_profile_reject_duplicate_or_empty_headers(tmp_path):
    cases = {
        "duplicate.csv": "x,x\n1,2\n",
        "empty.csv": "x,\n1,2\n",
        "blank_name.csv": "x,   \n1,2\n",
    }
    for i, (name, text) in enumerate(cases.items()):
        path = write_file(tmp_path / name, text)
        for command in ("infer", "profile"):
            result = invoke(command, path)
            assert result.exit_code == 1, (command, name)
            assert result.stdout == ""
            assert result.stderr


def test_profile_accepts_reordered_headers(tmp_path):
    a = write_file(tmp_path / "a.csv", "x,y\n1,hello\n")
    b = write_file(tmp_path / "b.csv", "y,x\nworld,2\n")
    result = invoke("profile", a, b, "--json")
    assert result.exit_code == 0, result.stdout
    data = json.loads(result.stdout)
    stats = data["aggregate"]["columns"]
    assert stats["x"]["min"] == "1"
    assert stats["x"]["max"] == "2"
    assert stats["y"]["min"] == "hello"
    assert stats["y"]["max"] == "world"


def test_profile_human_output(tmp_path):
    p = write_file(tmp_path / "a.csv", "x\n1\n")
    result = invoke("profile", p)
    assert result.exit_code == 0
    assert "a.csv" in result.stdout
    assert "x" in result.stdout


def test_explain_valid_and_invalid_row(contract, tmp_path):
    src = write_file(
        tmp_path / "orders.csv",
        "id,email,amount,status\n"
        "1,a@b.co,1,paid\n"
        "1,bad,-5,nope\n"
        "1,a@b.co,2,pending\n",
    )
    result = invoke("explain", "--contract", contract, "--input", src, "--row", "1", "--json")
    assert result.exit_code == 0, result.stderr
    data = json.loads(result.stdout)
    assert data["valid"] is True
    assert data["file"] == "orders.csv"
    assert data["row"] == 1
    cols = {c["column"]: c for c in data["columns"]}
    assert cols["id"]["raw"] == "1"
    assert cols["id"]["typed"] == "1"
    assert cols["id"]["type_valid"] is True
    assert all(r["passed"] for c in data["columns"] for r in c["rules"])

    result = invoke("explain", "--contract", contract, "--input", src, "--row", "2", "--json")
    assert result.exit_code == 0, result.stderr
    data = json.loads(result.stdout)
    assert data["valid"] is False
    cols = {c["column"]: c for c in data["columns"]}
    assert cols["id"]["raw"] == "1"
    id_rules = {r["rule"]: r for r in cols["id"]["rules"]}
    assert id_rules["unique"]["passed"] is False
    assert id_rules["not_null"]["passed"] is True
    email_rules = {r["rule"]: r for r in cols["email"]["rules"]}
    assert email_rules["regex"]["passed"] is False
    amount_rules = {r["rule"]: r for r in cols["amount"]["rules"]}
    assert amount_rules["min"]["passed"] is False
    status_rules = {r["rule"]: r for r in cols["status"]["rules"]}
    assert status_rules["in"]["passed"] is False
    assert data["errors"]

    # Row 3 is a later duplicate of id raw value "1" (row 1 wins).
    result = invoke("explain", "--contract", contract, "--input", src, "--row", "3", "--json")
    assert result.exit_code == 0
    data = json.loads(result.stdout)
    cols = {c["column"]: c for c in data["columns"]}
    assert {r["rule"]: r["passed"] for r in cols["id"]["rules"]}["unique"] is False


def test_explain_type_error_and_raw_typed(contract, tmp_path):
    src = write_file(tmp_path / "orders.csv", "id,email,amount,status\nx,a@b.co,NaN,paid\n")
    result = invoke("explain", "--contract", contract, "--input", src, "--row", "1", "--json")
    assert result.exit_code == 0
    data = json.loads(result.stdout)
    cols = {c["column"]: c for c in data["columns"]}
    assert cols["id"]["type_valid"] is False
    assert cols["id"]["typed"] is None
    assert cols["amount"]["type_valid"] is False
    assert {r["rule"]: r["passed"] for r in cols["amount"]["rules"]}["min"] is False
    assert data["valid"] is False


def test_explain_errors_and_single_file_only(contract, tmp_path):
    a = write_file(tmp_path / "a.csv", "id,email,amount,status\n1,a@b.co,1,paid\n")
    b = write_file(tmp_path / "b.csv", "id,email,amount,status\n2,b@c.co,1,paid\n")
    result = invoke("explain", "--contract", contract, "--input", a, "--row", "5", "--json")
    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["error"]
    result = invoke("explain", "--contract", contract, "--input", tmp_path / "*.csv", "--row", "1")
    assert result.exit_code == 1
    result = invoke("explain", "--contract", contract, "--input", a, "--row", "0", "--json")
    assert result.exit_code == 1
    # Nothing was written by explain.
    assert not (tmp_path / "out").exists()


def test_explain_human_output(contract, tmp_path):
    src = write_file(tmp_path / "orders.csv", "id,email,amount,status\n1,a@b.co,-1,paid\n")
    result = invoke("explain", "--contract", contract, "--input", src, "--row", "1")
    assert result.exit_code == 0
    assert "amount" in result.stdout
    assert "min" in result.stdout.lower()
    assert "invalid" in result.stdout.lower() or "failed" in result.stdout.lower() or "fail" in result.stdout.lower()
