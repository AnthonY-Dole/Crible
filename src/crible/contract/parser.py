from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from .model import (
    ALL_RULES,
    ARG_RULES,
    NO_ARG_RULES,
    RULE_TYPES,
    TYPES,
    Column,
    Contract,
    ContractError,
    Rule,
)
from .values import _comparable, _normalize_rule_value


class _UniqueKeyLoader(yaml.SafeLoader):
    pass


def _construct_mapping(
    loader: _UniqueKeyLoader, node: yaml.MappingNode, deep: bool = False
) -> dict[Any, Any]:
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        try:
            hash(key)
        except TypeError as exc:
            raise ContractError(f"contract key is not a scalar: {key!r}") from exc
        if key in mapping:
            raise ContractError(f"duplicate key {key!r} in contract")
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping
)


def _parse_rule(type_name: str, item: Any) -> Rule:
    if isinstance(item, str):
        name = item
        if name not in ALL_RULES:
            raise ContractError(f"unknown rule {name!r}")
        if name in ARG_RULES:
            raise ContractError(f"rule {name!r} requires a value")
        if type_name not in RULE_TYPES[name]:
            raise ContractError(f"rule {name!r} is not applicable to type {type_name!r}")
        return Rule(name, None)

    if isinstance(item, dict):
        if len(item) != 1:
            keys = ", ".join(str(k) for k in item)
            raise ContractError(f"rule mapping must contain exactly one key, got: {keys}")
        name, value = next(iter(item.items()))
        if not isinstance(name, str) or name not in ALL_RULES:
            raise ContractError(f"unknown rule {name!r}")
        if name in NO_ARG_RULES:
            raise ContractError(f"rule {name!r} does not take a value")
        if type_name not in RULE_TYPES[name]:
            raise ContractError(f"rule {name!r} is not applicable to type {type_name!r}")
        return Rule(name, _normalize_rule_value(type_name, name, value))

    raise ContractError(f"invalid rule entry {item!r}")


def _build_column(name: str, type_name: Any, raw_rules: Any) -> Column:
    if not isinstance(type_name, str) or type_name not in TYPES:
        raise ContractError(f"column {name!r} has unknown or missing type {type_name!r}")

    if raw_rules is None or not isinstance(raw_rules, list):
        raise ContractError(f"column {name!r} 'rules' must be a list")

    rules: list[Rule] = []
    seen: set[str] = set()
    for item in raw_rules:
        rule = _parse_rule(type_name, item)
        if rule.name in seen:
            raise ContractError(f"duplicate rule {rule.name!r} on column {name!r}")
        seen.add(rule.name)
        rules.append(rule)

    minimum = next((r for r in rules if r.name == "min"), None)
    maximum = next((r for r in rules if r.name == "max"), None)
    if (
        minimum
        and maximum
        and _comparable(type_name, minimum.value) > _comparable(type_name, maximum.value)
    ):
        raise ContractError(f"column {name!r}: min must be less than or equal to max")

    return Column(name=name, type=type_name, rules=rules)


def _parse_column(raw: Any, index: int) -> Column:
    if not isinstance(raw, dict):
        raise ContractError(f"column #{index + 1} must be a mapping")
    allowed = {"name", "type", "rules"}
    unknown = sorted(str(k) for k in raw if k not in allowed)
    if unknown:
        raise ContractError(f"unknown column key(s): {', '.join(unknown)}")

    name = raw.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ContractError(f"column #{index + 1} 'name' must be a non-empty string")
    return _build_column(name, raw.get("type"), raw.get("rules", []))


def _parse_compact_column(name: Any, raw: Any, index: int) -> Column:
    if not isinstance(name, str) or not name.strip():
        raise ContractError(f"column #{index + 1} 'name' must be a non-empty string")
    if isinstance(raw, str):
        type_name, raw_rules = raw, []
    elif isinstance(raw, list):
        if not raw:
            raise ContractError(f"column {name!r} must define a type")
        type_name, raw_rules = raw[0], raw[1:]
    else:
        raise ContractError(f"column {name!r} must be a type or a list starting with a type")
    return _build_column(name, type_name, raw_rules)


def load_contract(path: str | Path) -> Contract:
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ContractError(f"cannot read contract {path}: {exc}") from exc

    try:
        data = yaml.load(text, Loader=_UniqueKeyLoader)
    except ContractError:
        raise
    except yaml.YAMLError as exc:
        raise ContractError(f"invalid YAML in contract {path}: {exc}") from exc

    if not isinstance(data, dict):
        raise ContractError("contract must be a mapping")

    allowed_top = {"name", "columns"}
    unknown = sorted(str(k) for k in data if k not in allowed_top)
    if unknown:
        raise ContractError(f"unknown top-level key(s): {', '.join(unknown)}")

    name = data.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ContractError("contract 'name' must be a non-empty string")

    raw_columns = data.get("columns")
    if not raw_columns:
        raise ContractError("contract must define a non-empty 'columns' list or mapping")
    if isinstance(raw_columns, list):
        columns = [_parse_column(raw, i) for i, raw in enumerate(raw_columns)]
    elif isinstance(raw_columns, dict):
        columns = [
            _parse_compact_column(name, raw, i)
            for i, (name, raw) in enumerate(raw_columns.items())
        ]
    else:
        raise ContractError("contract 'columns' must be a list or a mapping")
    names = [c.name for c in columns]
    duplicates = sorted({n for n in names if names.count(n) > 1})
    if duplicates:
        raise ContractError(f"duplicate column name(s): {', '.join(duplicates)}")

    return Contract(name=name, columns=columns)
