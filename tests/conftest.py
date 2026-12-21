import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from crible.cli import app

runner = CliRunner()

REFERENCE_CONTRACT = r'''name: orders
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
      - regex: "^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$"
  - name: amount
    type: number
    rules:
      - min: 0
  - name: status
    type: string
    rules:
      - in: [paid, pending, refunded]
'''


def invoke(*args):
    return runner.invoke(app, [str(a) for a in args])


@pytest.fixture
def contract(tmp_path):
    path = tmp_path / "orders.yaml"
    path.write_text(REFERENCE_CONTRACT, encoding="utf-8")
    return path


@pytest.fixture
def simple_contract(tmp_path):
    path = tmp_path / "simple.yaml"
    path.write_text(
        "name: simple\ncolumns:\n"
        "  - name: id\n    type: integer\n    rules:\n      - not_null\n      - unique\n"
        "  - name: label\n    type: string\n",
        encoding="utf-8",
    )
    return path


def write_file(path, text, encoding="utf-8"):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(text, bytes):
        path.write_bytes(text)
    else:
        path.write_text(text, encoding=encoding)
    return path


def run(contract, inputs, out_dir, *extra):
    args = ["run", "--contract", contract, "--out-dir", out_dir]
    for item in inputs:
        args.extend(["--input", item])
    args.extend(extra)
    return invoke(*args)


def csv_field(value):
    if any(ch in value for ch in ',"\r\n'):
        return '"' + value.replace('"', '""') + '"'
    return value


def json_stdout(result):
    return json.loads(result.stdout)


def read_jsonl(path):
    path = Path(path)
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def temp_entries(parent):
    return [p.name for p in Path(parent).iterdir() if "crible" in p.name and p.name.endswith(tuple("0123456789abcdef"))]
