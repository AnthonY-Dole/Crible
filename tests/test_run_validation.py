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


def test_headers_missing_extra_duplicate_and_reordered(contract, tmp_path):
    out = tmp_path / "out"
    cases = {
        "missing.csv": "id,email,amount\n1,a@b.co,1\n",
        "extra.csv": "id,email,amount,status,x\n1,a@b.co,1,paid,2\n",
        "dup.csv": "id,email,amount,status,id\n1,a@b.co,1,paid,2\n",
    }
    for name, text in cases.items():
        p = write_file(tmp_path / name, text)
        result = run(contract, [p], tmp_path / f"out-{name}")
        assert result.exit_code == 1
        assert not (tmp_path / f"out-{name}").exists()

    reordered = write_file(tmp_path / "reordered.csv", "status,id,amount,email\npaid,1,1,a@b.co\n")
    out2 = tmp_path / "out-ok"
    assert run(contract, [reordered], out2).exit_code == 0
    assert (out2 / "clean" / "reordered.csv").read_text() == "id,email,amount,status\n1,a@b.co,1,paid\n"


def test_empty_header_and_no_header_block(contract, tmp_path):
    for i, text in enumerate(["", "\n\n\n"]):
        src = write_file(tmp_path / f"empty{i}.csv", text)
        out = tmp_path / f"out{i}"
        result = run(contract, [src], out, "--json")
        assert result.exit_code == 1
        payload = json_stdout(result)
        assert payload["status"] == "blocked"
        assert payload["blocking_errors"]
        assert not out.exists()


@pytest.mark.parametrize(
    "name,content",
    [
        ("wrong_fields.csv", "id,email,amount,status\n1,a@b.co,1\n"),
        ("too_many.csv", "id,email,amount,status\n1,a@b.co,1,paid,extra\n"),
        ("unclosed_quote.csv", 'id,email,amount,status\n1,"a@b.co,1,paid\n'),
        ("char_after_quote.csv", 'id,email,amount,status\n1,"a@b.co"x,1,paid\n'),
        ("invalid_utf8.csv", b"id,email,amount,status\n1,\xff@b.co,1,paid\n"),
    ],
)
def test_corruption_blocks_and_cleans_up(contract, tmp_path, name, content):
    src = write_file(tmp_path / name, content)
    out = tmp_path / "out"
    result = run(contract, [src], out, "--json")
    assert result.exit_code == 1
    payload = json_stdout(result)
    assert payload["status"] == "blocked"
    assert payload["blocking_errors"]
    assert not out.exists()
    assert not list(tmp_path.glob(".out.tmp-*"))


def test_one_corrupt_file_blocks_whole_multi_file_run(contract, tmp_path):
    good = write_file(tmp_path / "good.csv", "id,email,amount,status\n1,a@b.co,1,paid\n")
    bad = write_file(tmp_path / "bad.csv", "id,email,amount,status\n2,b@c.co,1,paid,oops\n")
    out = tmp_path / "out"
    result = run(contract, [good, bad], out, "--json")
    assert result.exit_code == 1
    payload = json_stdout(result)
    assert payload["status"] == "blocked"
    assert any("bad.csv" in msg for msg in payload["blocking_errors"])
    assert not out.exists()
    assert not list(tmp_path.glob(".out.tmp-*"))


def test_multiple_files_and_different_header_order(contract, tmp_path):
    data = tmp_path / "data"
    write_file(data / "b.csv", "id,email,amount,status\n2,b@c.co,2,pending\n")
    write_file(data / "a.csv", "status,id,email,amount\npaid,1,a@b.co,1\n")
    write_file(data / "c.txt", "id,email,amount,status\n3,c@d.co,3,refunded\n")
    out = tmp_path / "out"
    result = run(contract, [str(data / "*.csv")], out)
    assert result.exit_code == 0
    assert (out / "clean" / "a.csv").read_text() == "id,email,amount,status\n1,a@b.co,1,paid\n"
    assert (out / "clean" / "b.csv").read_text() == "id,email,amount,status\n2,b@c.co,2,pending\n"
    report = json.loads((out / "report.json").read_text())
    assert [f["file"] for f in report["files"]] == ["a.csv", "b.csv"]
    assert report["totals"] == {"read": 2, "accepted": 2, "rejected": 0}


def test_same_basename_in_different_dirs_preserves_tree_and_unmatched_glob_blocks(contract, tmp_path):
    d1 = tmp_path / "one"
    d2 = tmp_path / "two"
    write_file(d1 / "x.csv", "id,email,amount,status\n1,a@b.co,1,paid\n")
    write_file(d2 / "x.csv", "id,email,amount,status\n2,b@c.co,2,paid\n")
    out = tmp_path / "out"
    result = run(contract, [d1 / "x.csv", d2 / "x.csv"], out, "--json")
    assert result.exit_code == 0, result.stdout
    assert (out / "clean" / "one" / "x.csv").read_text() == "id,email,amount,status\n1,a@b.co,1,paid\n"
    assert (out / "clean" / "two" / "x.csv").read_text() == "id,email,amount,status\n2,b@c.co,2,paid\n"
    assert (out / "rejected" / "one" / "x.csv.jsonl").exists()
    assert json_stdout(result)["files"][0]["file"] == "one/x.csv"

    result = run(contract, [str(tmp_path / "none*.csv")], tmp_path / "out2", "--json")
    assert result.exit_code == 1
    assert json_stdout(result)["status"] == "blocked"
    assert not (tmp_path / "out2").exists()


def test_duplicate_same_input_path_blocks(contract, tmp_path):
    src = write_file(tmp_path / "x.csv", "id,email,amount,status\n1,a@b.co,1,paid\n")
    out = tmp_path / "out"
    result = run(contract, [src, src], out, "--json")
    assert result.exit_code == 1
    assert "duplicate input file" in " ".join(json_stdout(result)["blocking_errors"])
    assert not out.exists()


def test_delimiter_encoding_bom_and_latin1(tmp_path):
    contract = tmp_path / "c.yaml"
    contract.write_text("name: c\ncolumns:\n  - name: a\n    type: string\n  - name: b\n    type: string\n")
    good = write_file(tmp_path / "semi.csv", "a;b\n\"x;y\";\"漢\"\n", encoding="utf-8")
    out = tmp_path / "out"
    assert run(contract, [good], out, "--delimiter", ";").exit_code == 0
    assert (out / "clean" / "semi.csv").read_text() == "a,b\nx;y,漢\n"

    bom = tmp_path / "bom.csv"
    bom.write_bytes("\ufeffa,b\r\n1,2\r\n".encode("utf-8"))
    out2 = tmp_path / "out2"
    assert run(contract, [bom], out2).exit_code == 0
    assert (out2 / "clean" / "bom.csv").read_text() == "a,b\n1,2\n"

    latin = tmp_path / "latin.csv"
    latin.write_bytes("a,b\nüber,2\n".encode("latin-1"))
    out3 = tmp_path / "out3"
    assert run(contract, [latin], out3, "--encoding", "latin-1").exit_code == 0
    assert (out3 / "clean" / "latin.csv").read_text(encoding="utf-8") == "a,b\nüber,2\n"

    # latin-1 bytes are invalid UTF-8 by default
    out4 = tmp_path / "out4"
    res = run(contract, [latin], out4, "--json")
    assert res.exit_code == 1
    assert json_stdout(res)["status"] == "blocked"
    assert not out4.exists()


def test_invalid_delimiter_and_encoding_are_usage_or_blocking_errors(contract, tmp_path):
    src = write_file(tmp_path / "a.csv", "id,email,amount,status\n1,a@b.co,1,paid\n")
    for i, extra in enumerate([["--delimiter", ";;"], ["--encoding", "utf-16"], ["--delimiter", ""]]):
        res = run(contract, [src], tmp_path / f"out{i}", *extra)
        assert res.exit_code == 1
        assert not (tmp_path / f"out{i}").exists()


