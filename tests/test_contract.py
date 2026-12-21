from pathlib import Path

import pytest

from crible.contract import ContractError, load_contract


def load(tmp_path, text, name="c.yaml"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return load_contract(path)


def test_reference_contract_is_valid(tmp_path):
    from conftest import REFERENCE_CONTRACT

    contract = load(tmp_path, REFERENCE_CONTRACT)
    assert contract.name == "orders"
    assert [c.name for c in contract.columns] == ["id", "email", "amount", "status"]
    assert [c.type for c in contract.columns] == ["integer", "string", "number", "string"]
    assert [r.name for r in contract.columns[0].rules] == ["not_null", "unique"]
    assert [r.name for r in contract.columns[1].rules] == ["not_null", "regex"]
    assert contract.columns[1].rules[1].value == r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


def test_all_types_and_applicable_rules_are_valid(tmp_path):
    text = """name: all
columns:
  - name: s
    type: string
    rules:
      - not_null
      - unique
      - in: [a, B]
      - regex: "^[a-z]+$"
      - max_length: 10
  - name: i
    type: integer
    rules:
      - min: -2
      - max: 5
      - in: [1, 2]
  - name: n
    type: number
    rules:
      - min: 0.5
      - max: 10
      - in: [1, 1.5]
  - name: b
    type: boolean
    rules:
      - in: [true, false]
  - name: d
    type: date
    rules:
      - min: "2024-01-01"
      - max: "2024-12-31"
      - in: ["2024-01-01"]
  - name: dt
    type: datetime
    rules:
      - min: "2024-01-01T00:00:00Z"
      - max: "2024-12-31T23:59:59+02:00"
      - in: ["2024-01-01T00:00:00.5+00:00"]
"""
    contract = load(tmp_path, text)
    assert len(contract.columns) == 6


@pytest.mark.parametrize(
    "text, fragment",
    [
        ("name: x\ncolumns: []\n", "columns"),
        ("name: x\ncolumns:\n  - name: a\n", "type"),
        ("name: x\ncolumns:\n  - type: string\n", "name"),
        ("name: x\ncolumns:\n  - name: a\n    type: nope\n", "type"),
        ("name: x\ncolumns:\n  - name: a\n    type: string\n    extra: 1\n", "extra"),
        ("name: x\nextra: 1\ncolumns:\n  - name: a\n    type: string\n", "extra"),
        ("name: x\ncolumns:\n  - name: a\n    type: string\n    rules:\n      - nope\n", "nope"),
        ("name: x\ncolumns:\n  - name: a\n    type: string\n    rules:\n      - min: 1\n", "min"),
        ("name: x\ncolumns:\n  - name: a\n    type: string\n    rules:\n      - max: 1\n", "max"),
        ("name: x\ncolumns:\n  - name: a\n    type: string\n    rules:\n      - max_length: 1\n      - max_length: 2\n", "duplicate"),
        ("name: x\ncolumns:\n  - name: a\n    type: integer\n    rules:\n      - regex: " + '"x"\n', "regex"),
        ("name: x\ncolumns:\n  - name: a\n    type: integer\n    rules:\n      - max_length: 2\n", "max_length"),
        ("name: x\ncolumns:\n  - name: a\n    type: string\n    rules:\n      - regex: " + '"[a"\n', "regex"),
        ("name: x\ncolumns:\n  - name: a\n    type: string\n    rules:\n      - regex: 12\n", "regex"),
        ("name: x\ncolumns:\n  - name: a\n    type: integer\n    rules:\n      - min: " + '"1"\n', "min"),
        ("name: x\ncolumns:\n  - name: a\n    type: integer\n    rules:\n      - min: 2\n      - max: 1\n", "min"),
        ("name: x\ncolumns:\n  - name: a\n    type: string\n    rules:\n      - max_length: -1\n", "max_length"),
        ("name: x\ncolumns:\n  - name: a\n    type: string\n    rules:\n      - max_length: true\n", "max_length"),
        ("name: x\ncolumns:\n  - name: a\n    type: string\n    rules:\n      - in: " + '"a"\n', "in"),
        ("name: x\ncolumns:\n  - name: a\n    type: string\n    rules:\n      - in: [1]\n", "in"),
        ("name: x\ncolumns:\n  - name: a\n    type: boolean\n    rules:\n      - in: [1]\n", "in"),
        ("name: x\ncolumns:\n  - name: a\n    type: integer\n    rules:\n      - in: [1.5]\n", "in"),
        ("name: x\ncolumns:\n  - name: a\n    type: integer\n    rules:\n      - in: [" + "true]\n", "in"),
        ("name: x\ncolumns:\n  - name: a\n    type: date\n    rules:\n      - min: " + '"2024-02-30"\n', "min"),
        ("name: x\ncolumns:\n  - name: a\n    type: datetime\n    rules:\n      - max: " + '"2024-01-01 10:00:00"\n', "max"),
        ("name: x\ncolumns:\n  - name: a\n    type: string\n  - name: a\n    type: integer\n", "duplicate"),
        ("name: x\ncolumns:\n  - name: a\n    type: string\n    rules:\n      - not_null: true\n", "not_null"),
        ("name: x\ncolumns:\n  - name: a\n    type: string\n    rules:\n      - in: [a, null]\n", "in"),
        ("name: x\ncolumns:\n  - name: a\n    type: string\n    rules:\n      - not_null\n      - not_null\n", "duplicate"),
        ("name: x\ncolumns:\n  - name: a\n    type: string\n    rules:\n      - regex: a\n        extra: b\n", "regex"),
        ("name: \"\"\ncolumns:\n  - name: a\n    type: string\n", "name"),
        ("name: \"   \"\ncolumns:\n  - name: a\n    type: string\n", "name"),
        ("name: x\ncolumns:\n  - name: \"\"\n    type: string\n", "name"),
        ("- just\n- a list\n", "mapping"),
        ("name: a\nname: b\ncolumns:\n  - name: a\n    type: string\n", "duplicate"),
        ("name: x\ncolumns:\n  - name: a\n    type: string\n    rules: nope\n", "rules"),
        ("name: x\ncolumns:\n  - name: a\n    type: number\n    rules:\n      - min: .nan\n", "min"),
        ("name: x\ncolumns:\n  - name: a\n    type: number\n    rules:\n      - max: " + '.inf\n', "max"),
    ],
)
def test_invalid_contracts_raise_contract_error(tmp_path, text, fragment):
    with pytest.raises(ContractError) as exc:
        load(tmp_path, text)
    assert fragment.lower() in str(exc.value).lower()


def test_compact_contract_format_is_valid(tmp_path):
    text = r"""name: orders
columns:
  id: [integer, not_null, unique]
  email: [string, not_null, {regex: "^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$"}]
  amount: [number, {min: 0}]
  status: [string, {in: [paid, pending, refunded]}]
  note: string
"""
    contract = load(tmp_path, text)
    assert contract.name == "orders"
    assert contract.column_names == ["id", "email", "amount", "status", "note"]
    assert [c.type for c in contract.columns] == ["integer", "string", "number", "string", "string"]
    assert [r.name for r in contract.columns[0].rules] == ["not_null", "unique"]
    assert contract.columns[1].rules[1].value == r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
    assert contract.columns[2].rules[0].value == 0.0
    assert contract.columns[3].rules[0].value == ["paid", "pending", "refunded"]
    assert contract.columns[4].rules == []


@pytest.mark.parametrize(
    "text, fragment",
    [
        ("name: x\ncolumns: {}\n", "columns"),
        ("name: x\ncolumns:\n  1: integer\n", "name"),
        ("name: x\ncolumns:\n  \"\": integer\n", "name"),
        ("name: x\ncolumns:\n  \"   \": integer\n", "name"),
        ("name: x\ncolumns:\n  id: nope\n", "type"),
        ("name: x\ncolumns:\n  id: 12\n", "type"),
        ("name: x\ncolumns:\n  id: []\n", "type"),
        ("name: x\ncolumns:\n  id: [not_null, integer]\n", "type"),
        ("name: x\ncolumns:\n  id: [integer, nope]\n", "nope"),
        ("name: x\ncolumns:\n  id: [integer, regex: x]\n", "regex"),
        ("name: x\ncolumns:\n  id: [integer, {min: 2}, {max: 1}]\n", "min"),
        ("name: x\ncolumns:\n  id: [integer, not_null, not_null]\n", "duplicate"),
        ("name: x\ncolumns:\n  id: [integer, {min: 1}, {min: 2}]\n", "duplicate"),
        ("name: x\ncolumns:\n  id: {type: integer}\n", "type"),
        ("name: x\ncolumns:\n  id: integer\n  id: string\n", "duplicate"),
    ],
)
def test_invalid_compact_contracts_raise_contract_error(tmp_path, text, fragment):
    with pytest.raises(ContractError) as exc:
        load(tmp_path, text)
    assert fragment.lower() in str(exc.value).lower()


def test_invalid_yaml_syntax_and_missing_file(tmp_path):
    with pytest.raises(ContractError):
        load(tmp_path, "name: [unclosed\n")
    with pytest.raises(ContractError):
        load_contract(tmp_path / "missing.yaml")


def test_rule_value_mapping_cannot_have_multiple_keys(tmp_path):
    text = "name: x\ncolumns:\n  - name: a\n    type: string\n    rules:\n      - {regex: a, max_length: 2}\n"
    with pytest.raises(ContractError):
        load(tmp_path, text)


def test_validate_cli_valid_and_invalid(tmp_path):
    from conftest import invoke
    from conftest import REFERENCE_CONTRACT

    good = tmp_path / "good.yaml"
    good.write_text(REFERENCE_CONTRACT)
    result = invoke("validate", good)
    assert result.exit_code == 0
    result = invoke("validate", good, "--json")
    assert result.exit_code == 0
    assert json.loads(result.stdout)["valid"] is True

    bad = tmp_path / "bad.yaml"
    bad.write_text("name: x\ncolumns: []\n")
    result = invoke("validate", bad, "--json")
    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["valid"] is False
    assert payload["errors"]
    result = invoke("validate", bad)
    assert result.exit_code == 1

    result = invoke("validate", tmp_path / "nope.yaml", "--json")
    assert result.exit_code == 1
    assert json.loads(result.stdout)["valid"] is False


import json
