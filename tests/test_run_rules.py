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


def test_each_rule_rejects_and_multiple_errors_per_row(contract, tmp_path):
    src = write_file(
        tmp_path / "orders.csv",
        "id,email,amount,status\n"
        "1,a@b.co,1,paid\n"
        "1,not-an-email,-5,bad\n"
        ",x@y.co,2,paid\n"
        "x,bad,bad,nope\n",
    )
    out = tmp_path / "out"
    result = run(contract, [src], out)
    assert result.exit_code == 0
    clean, rejected, report_path = out_paths(out)
    rej = read_jsonl(rejected)
    # Row 2 has unique, regex, min, in
    row2 = next(r for r in rej if r["row"] == 2)
    assert {(e["column"], e["rule"]) for e in row2["errors"]} == {
        ("id", "unique"),
        ("email", "regex"),
        ("amount", "min"),
        ("status", "in"),
    }
    # Row 3 not_null
    row3 = next(r for r in rej if r["row"] == 3)
    assert row3["errors"] == [
        {
            "column": "id",
            "rule": "not_null",
            "value": None,
            "message": "value must not be null",
        }
    ]
    # Row 4 type error also fails in/min (rules only ignored for null)
    row4 = next(r for r in rej if r["row"] == 4)
    by_key = {(e["column"], e["rule"]): e for e in row4["errors"]}
    assert ("id", "type") in by_key
    assert ("email", "regex") in by_key
    assert ("amount", "type") in by_key
    assert ("amount", "min") in by_key
    assert ("status", "in") in by_key
    assert all(e["value"] is not None for e in row4["errors"])

    report = json.loads(report_path.read_text())
    assert report["status"] == "ok"
    assert report["totals"] == {"read": 4, "accepted": 1, "rejected": 3}
    assert report["reject_rate"] == 0.75
    assert report["rejections_by_rule"]["unique"] == 1
    assert report["rejections_by_rule"]["regex"] == 2
    assert report["rejections_by_rule"]["min"] == 2
    assert report["rejections_by_rule"]["type"] == 2
    assert report["rejections_by_rule"]["not_null"] == 1
    assert report["rejections_by_rule"]["in"] == 2
    assert clean.read_text().splitlines() == [
        "id,email,amount,status",
        "1,a@b.co,1,paid",
    ]


def test_unique_is_per_file_first_occurrence_wins_raw_values(tmp_path):
    contract = tmp_path / "c.yaml"
    contract.write_text(
        "name: u\ncolumns:\n"
        "  - name: id\n    type: integer\n    rules:\n      - unique\n      - min: 0\n"
    )
    write_file(tmp_path / "a.csv", "id\n1\n01\n1\n-1\n-1\n")
    write_file(tmp_path / "b.csv", "id\n1\n1\n")
    out = tmp_path / "out"
    result = run(contract, [tmp_path / "a.csv", tmp_path / "b.csv"], out)
    assert result.exit_code == 0
    rej_a = read_jsonl(out / "rejected" / "a.csv.jsonl")
    assert [(r["row"], r["errors"]) for r in rej_a] == [
        (3, [{"column": "id", "rule": "unique", "value": "1", "message": "duplicate value"}]),
        (4, [{"column": "id", "rule": "min", "value": "-1", "message": "value is less than min 0"}]),
        (
            5,
            [
                {"column": "id", "rule": "unique", "value": "-1", "message": "duplicate value"},
                {"column": "id", "rule": "min", "value": "-1", "message": "value is less than min 0"},
            ],
        ),
    ]
    rej_b = read_jsonl(out / "rejected" / "b.csv.jsonl")
    assert [r["row"] for r in rej_b] == [2]
    # Row 1 of a is kept as an integer even though "01" also exists; raw values stay untouched.
    assert (out / "clean" / "a.csv").read_text() == "id\n1\n01\n"
    assert (out / "clean" / "b.csv").read_text() == "id\n1\n"


def test_unique_independent_of_other_rules(tmp_path):
    contract = tmp_path / "c.yaml"
    contract.write_text(
        "name: u\ncolumns:\n  - name: id\n    type: integer\n    rules:\n      - unique\n      - min: 0\n"
    )
    write_file(tmp_path / "a.csv", "id\n-1\n-1\n")
    out = tmp_path / "out"
    assert run(contract, [tmp_path / "a.csv"], out).exit_code == 0
    rej = read_jsonl(out / "rejected" / "a.csv.jsonl")
    assert [r["row"] for r in rej] == [1, 2]
    assert [e["rule"] for e in rej[0]["errors"]] == ["min"]
    assert {e["rule"] for e in rej[1]["errors"]} == {"min", "unique"}
    assert (out / "clean" / "a.csv").read_text() == "id\n"


@pytest.mark.parametrize(
    "value",
    ["1.0", " 1", "1 ", "1_000", "1,000", "0x10", "abc", "", "1e2"],
)
def test_integer_strict_parsing(tmp_path, value):
    contract = tmp_path / "c.yaml"
    contract.write_text("name: t\ncolumns:\n  - name: n\n    type: integer\n")
    write_file(tmp_path / "a.csv", f"n\n{csv_field(value)}\n")
    out = tmp_path / "out"
    assert run(contract, [tmp_path / "a.csv"], out).exit_code == 0
    if value == "":
        assert (out / "clean" / "a.csv").read_text() == "n\n"
        assert read_jsonl(out / "rejected" / "a.csv.jsonl") == []
    else:
        rej = read_jsonl(out / "rejected" / "a.csv.jsonl")
        assert rej and rej[0]["errors"][0]["rule"] == "type"
        assert rej[0]["errors"][0]["value"] == value
        assert (out / "clean" / "a.csv").read_text() == "n\n"


@pytest.mark.parametrize(
    "value",
    ["NaN", "nan", "Inf", "-Inf", "infinity", "1,5", " 1", "1 ", "1_0", "1.", "1e999", "0x1p2"],
)
def test_number_rejects_non_finite_and_malformed(tmp_path, value):
    contract = tmp_path / "c.yaml"
    contract.write_text("name: t\ncolumns:\n  - name: n\n    type: number\n")
    write_file(tmp_path / "a.csv", f"n\n{csv_field(value)}\n")
    out = tmp_path / "out"
    assert run(contract, [tmp_path / "a.csv"], out).exit_code == 0
    rej = read_jsonl(out / "rejected" / "a.csv.jsonl")
    assert rej and rej[0]["errors"][0]["rule"] == "type"
    assert rej[0]["errors"][0]["value"] == value
    assert read_jsonl(out / "rejected" / "a.csv.jsonl")[0]["errors"][0]["message"]


@pytest.mark.parametrize("value", ["1", "+1", "-1.5", ".5", "1.", "1e3", "1E-2", "+1.2e+3", "-0.0"])
def test_number_valid_forms(tmp_path, value):
    contract = tmp_path / "c.yaml"
    contract.write_text("name: t\ncolumns:\n  - name: n\n    type: number\n")
    write_file(tmp_path / "a.csv", f"n\n{value}\n")
    out = tmp_path / "out"
    assert run(contract, [tmp_path / "a.csv"], out).exit_code == 0
    rej = read_jsonl(out / "rejected" / "a.csv.jsonl")
    if value == "1.":
        assert rej and rej[0]["errors"][0]["rule"] == "type"
    else:
        assert rej == []


@pytest.mark.parametrize("value", ["True", "FALSE", "1", "0", "yes", " true", "true "])
def test_boolean_strict(tmp_path, value):
    contract = tmp_path / "c.yaml"
    contract.write_text("name: t\ncolumns:\n  - name: b\n    type: boolean\n")
    write_file(tmp_path / "a.csv", f"b\n{value}\n")
    out = tmp_path / "out"
    assert run(contract, [tmp_path / "a.csv"], out).exit_code == 0
    rej = read_jsonl(out / "rejected" / "a.csv.jsonl")
    assert rej and rej[0]["errors"][0]["rule"] == "type"


@pytest.mark.parametrize(
    "value",
    ["2024-02-30", "2023-02-29", "2024-1-01", "2024-01-1", "0000-01-01", "2024/01/01", "2024-13-01"],
)
def test_date_strict(tmp_path, value):
    contract = tmp_path / "c.yaml"
    contract.write_text("name: t\ncolumns:\n  - name: d\n    type: date\n")
    write_file(tmp_path / "a.csv", f"d\n{value}\n")
    out = tmp_path / "out"
    assert run(contract, [tmp_path / "a.csv"], out).exit_code == 0
    rej = read_jsonl(out / "rejected" / "a.csv.jsonl")
    assert rej and rej[0]["errors"][0]["rule"] == "type"


@pytest.mark.parametrize(
    "value",
    [
        "2024-01-01",
        "2024-01-01 10:00:00",
        "2024-01-01T10:00",
        "2024-01-01T10:00:00.",
        "2024-01-01T24:00:00",
        "2024-01-01T10:00:00+24:00",
        "2024-01-01T10:00:00+02:99",
        "2024-01-01T10:00:00z",
        "2024-02-30T10:00:00",
        "0000-01-01T00:00:00Z",
        "2024-01-01T10:00:00ZZ",
    ],
)
def test_datetime_strict(tmp_path, value):
    contract = tmp_path / "c.yaml"
    contract.write_text("name: t\ncolumns:\n  - name: dt\n    type: datetime\n")
    write_file(tmp_path / "a.csv", f"dt\n{value}\n")
    out = tmp_path / "out"
    assert run(contract, [tmp_path / "a.csv"], out).exit_code == 0
    rej = read_jsonl(out / "rejected" / "a.csv.jsonl")
    assert rej and rej[0]["errors"][0]["rule"] == "type", value


@pytest.mark.parametrize(
    "value",
    [
        "2024-02-29T00:00:00",
        "2024-01-01T10:00",
        "2024-01-01T10:00:00",
        "2024-01-01T10:00:00.123456",
        "2024-01-01T10:00:00Z",
        "2024-01-01T10:00:00+02:00",
        "2024-01-01T10:00:00-05:30",
    ],
)
def test_datetime_valid(tmp_path, value):
    contract = tmp_path / "c.yaml"
    contract.write_text("name: t\ncolumns:\n  - name: dt\n    type: datetime\n")
    write_file(tmp_path / "a.csv", f"dt\n{value}\n")
    out = tmp_path / "out"
    assert run(contract, [tmp_path / "a.csv"], out).exit_code == 0
    # T10:00 has no seconds, so it is invalid per the contract examples.
    rej = read_jsonl(out / "rejected" / "a.csv.jsonl")
    if value == "2024-01-01T10:00":
        assert rej and rej[0]["errors"][0]["rule"] == "type"
    else:
        assert rej == []


def test_in_case_sensitive_regex_fullmatch_and_max_length_unicode(tmp_path):
    contract = tmp_path / "c.yaml"
    contract.write_text(
        "name: t\ncolumns:\n"
        "  - name: s\n    type: string\n    rules:\n"
        "      - in: [paid]\n"
        "      - regex: \"[a-z]+\"\n"
        "      - max_length: 4\n"
    )
    write_file(
        tmp_path / "a.csv",
        "s\nPaid\npaid\npa\nabc\nabcd\n漢字漢字\n",
    )
    out = tmp_path / "out"
    assert run(contract, [tmp_path / "a.csv"], out).exit_code == 0
    rej = read_jsonl(out / "rejected" / "a.csv.jsonl")
    by_row = {r["row"]: {e["rule"] for e in r["errors"]} for r in rej}
    assert by_row[1] == {"in", "regex"}  # Paid: wrong case and uppercase
    assert 2 not in by_row  # paid passes every rule
    assert by_row[3] == {"in"}  # pa fails only in
    assert by_row[4] == {"in"}  # abc: fullmatch regex passes, but not in list
    assert by_row[5] == {"in"}  # abcd: regex and max_length pass
    # Four Unicode characters are four characters, not eight UTF-8 bytes.
    assert by_row[6] == {"in", "regex"}


def test_null_ignores_rules_except_not_null(tmp_path):
    contract = tmp_path / "c.yaml"
    contract.write_text(
        "name: t\ncolumns:\n  - name: s\n    type: string\n    rules:\n"
        "      - in: [a]\n      - regex: \"^a$\"\n      - max_length: 0\n"
        "  - name: n\n    type: integer\n    rules:\n      - min: 10\n      - max: 20\n"
    )
    write_file(tmp_path / "a.csv", "s,n\n,\n")
    out = tmp_path / "out"
    assert run(contract, [tmp_path / "a.csv"], out).exit_code == 0
    assert read_jsonl(out / "rejected" / "a.csv.jsonl") == []
    assert (out / "clean" / "a.csv").read_text() == "s,n\n,\n"


def test_min_max_inclusive_and_date_datetime_bounds(tmp_path):
    contract = tmp_path / "c.yaml"
    contract.write_text(
        "name: t\ncolumns:\n"
        "  - name: n\n    type: number\n    rules:\n      - min: 0\n      - max: 2.5\n"
        "  - name: d\n    type: date\n    rules:\n      - min: 2024-01-01\n      - max: 2024-01-31\n"
        "  - name: dt\n    type: datetime\n    rules:\n"
        "      - min: 2024-01-01T00:00:00Z\n      - max: 2024-01-01T01:00:00+01:00\n"
    )
    write_file(
        tmp_path / "a.csv",
        "n,d,dt\n"
        "0,2024-01-01,2024-01-01T00:00:00Z\n"
        "2.5,2024-01-31,2024-01-01T00:00:00Z\n"
        "2.51,2024-02-01,2024-01-01T00:00:01Z\n"
        "-0.01,2023-12-31,2023-12-31T23:59:59Z\n",
    )
    out = tmp_path / "out"
    assert run(contract, [tmp_path / "a.csv"], out).exit_code == 0
    rej = read_jsonl(out / "rejected" / "a.csv.jsonl")
    assert [r["row"] for r in rej] == [3, 4]
    assert {(e["column"], e["rule"]) for e in rej[0]["errors"]} == {("n", "max"), ("d", "max"), ("dt", "max")}
    assert {(e["column"], e["rule"]) for e in rej[1]["errors"]} == {("n", "min"), ("d", "min"), ("dt", "min")}


def test_in_typed_values(tmp_path):
    contract = tmp_path / "c.yaml"
    contract.write_text(
        "name: t\ncolumns:\n"
        "  - name: i\n    type: integer\n    rules:\n      - in: [1, 2]\n"
        "  - name: n\n    type: number\n    rules:\n      - in: [1.5, 2]\n"
        "  - name: b\n    type: boolean\n    rules:\n      - in: [true]\n"
        "  - name: d\n    type: date\n    rules:\n      - in: [\"2024-01-01\"]\n"
        "  - name: dt\n    type: datetime\n    rules:\n      - in: [\"2024-01-01T12:00:00Z\"]\n"
    )
    write_file(
        tmp_path / "a.csv",
        "i,n,b,d,dt\n"
        "1,1.5,true,2024-01-01,2024-01-01T13:00:00+01:00\n"
        "01,2.0,false,2024-01-02,2024-01-01T12:00:00Z\n"
        "1,1.5,true,2024-01-01,2024-01-01T12:00:01Z\n",
    )
    out = tmp_path / "out"
    assert run(contract, [tmp_path / "a.csv"], out).exit_code == 0
    rej = read_jsonl(out / "rejected" / "a.csv.jsonl")
    assert [r["row"] for r in rej] == [2, 3]
    assert {(e["column"], e["rule"]) for e in rej[0]["errors"]} == {
        ("b", "in"),
        ("d", "in"),
    }
    assert {(e["column"], e["rule"]) for e in rej[1]["errors"]} == {("dt", "in")}


