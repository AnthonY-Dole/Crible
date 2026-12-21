from datetime import date

import duckdb

from conftest import json_stdout, read_jsonl, run, write_file


def test_parquet_option_writes_typed_clean_files(tmp_path):
    contract = write_file(
        tmp_path / "types.yaml",
        "name: types\ncolumns:\n"
        "  id: [integer, not_null]\n"
        "  amount: number\n"
        "  active: boolean\n"
        "  day: date\n"
        "  label: string\n",
    )
    src = write_file(
        tmp_path / "data.csv",
        "label,id,amount,active,day\n"
        "ok,001,1.50,true,2024-02-29\n"
        "bad,x,1,true,2024-02-29\n",
    )
    out = tmp_path / "out"
    result = run(contract, [src], out, "--parquet", "--json")
    assert result.exit_code == 0, result.stdout
    assert json_stdout(result)["totals"] == {"read": 2, "accepted": 1, "rejected": 1}
    clean = out / "clean" / "data.parquet"
    assert clean.exists()
    assert not (out / "clean" / "data.csv").exists()
    con = duckdb.connect()
    try:
        schema = con.execute(f"DESCRIBE SELECT * FROM read_parquet('{clean}')").fetchall()
        rows = con.execute(f"SELECT * FROM read_parquet('{clean}')").fetchall()
    finally:
        con.close()
    assert [(item[0], item[1]) for item in schema] == [
        ("id", "BIGINT"),
        ("amount", "DOUBLE"),
        ("active", "BOOLEAN"),
        ("day", "DATE"),
        ("label", "VARCHAR"),
    ]
    assert rows == [(1, 1.5, True, date(2024, 2, 29), "ok")]
    assert read_jsonl(out / "rejected" / "data.csv.jsonl")[0]["row"] == 2


def test_parquet_empty_file_keeps_schema(tmp_path):
    contract = write_file(
        tmp_path / "ids.yaml", "name: ids\ncolumns:\n  id: [integer]\n  label: string\n"
    )
    src = write_file(tmp_path / "allbad.csv", "id,label\nx,bad\n")
    out = tmp_path / "out"
    result = run(contract, [src], out, "--parquet", "--json")
    assert result.exit_code == 0, result.stdout
    clean = out / "clean" / "allbad.parquet"
    assert clean.exists()
    con = duckdb.connect()
    try:
        schema = con.execute(f"DESCRIBE SELECT * FROM read_parquet('{clean}')").fetchall()
        count = con.execute(f"SELECT count(*) FROM read_parquet('{clean}')").fetchone()[0]
    finally:
        con.close()
    assert [(item[0], item[1]) for item in schema] == [
        ("id", "BIGINT"),
        ("label", "VARCHAR"),
    ]
    assert count == 0


def test_parquet_blocks_duplicate_output_stems(tmp_path):
    contract = write_file(
        tmp_path / "ids.yaml", "name: ids\ncolumns:\n  id: integer\n"
    )
    first = write_file(tmp_path / "a" / "data.csv", "id\n1\n")
    second = write_file(tmp_path / "a" / "data.tsv", "id\n2\n")
    out = tmp_path / "out"
    result = run(contract, [first, second], out, "--parquet", "--json")
    assert result.exit_code == 1
    assert not out.exists()
    assert "duplicate Parquet output 'data.parquet'" in result.stdout


def test_parquet_preserves_nested_input_tree(tmp_path):
    contract = write_file(
        tmp_path / "ids.yaml", "name: ids\ncolumns:\n  id: [integer, not_null]\n"
    )
    data = tmp_path / "data"
    write_file(data / "nested" / "sub" / "child.csv", "id\n2\ny\n")
    out = tmp_path / "out"
    result = run(
        contract, [str(data / "**" / "*.csv")], out, "--parquet", "--json"
    )
    assert result.exit_code == 0, result.stdout
    assert (out / "clean" / "nested" / "sub" / "child.parquet").exists()
    rejected = read_jsonl(
        out / "rejected" / "nested" / "sub" / "child.csv.jsonl"
    )
    assert [row["file"] for row in rejected] == ["nested/sub/child.csv"]
