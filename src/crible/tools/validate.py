from __future__ import annotations

from pathlib import Path
from typing import Any

from ..contract import ContractError, load_contract


def validate_contract_file(contract_path: str | Path) -> tuple[int, dict[str, Any]]:
    try:
        contract = load_contract(contract_path)
    except ContractError as exc:
        return 1, {"valid": False, "errors": [str(exc)]}
    columns = []
    for column in contract.columns:
        columns.append(
            {
                "name": column.name,
                "type": column.type,
                "rules": [
                    {"rule": rule.name, "value": rule.value}
                    for rule in column.rules
                ],
            }
        )
    return 0, {
        "valid": True,
        "name": contract.name,
        "columns": columns,
        "errors": [],
    }
