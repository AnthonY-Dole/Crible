from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import typer

from .contract import ContractError
from .errors import CribleError
from .run import blocked_report, run_cli_command
from .tools import (
    perform_explain,
    perform_infer,
    perform_profile,
    validate_contract_file,
)

_JSON_COMMANDS = {"run", "validate", "profile", "explain"}

_CLICK_EXCEPTIONS: tuple[type[BaseException], ...] = ()
_EXIT_EXCEPTIONS: tuple[type[BaseException], ...] = ()
try:
    from typer._click import exceptions as _typer_exceptions
    from typer._click import core as _typer_core

    _CLICK_EXCEPTIONS += (_typer_exceptions.ClickException,)
    _EXIT_EXCEPTIONS += (_typer_core.Exit,)
except Exception:
    pass
try:
    import click as _click

    _CLICK_EXCEPTIONS += (_click.ClickException,)
    _EXIT_EXCEPTIONS += (_click.exceptions.Exit,)
except Exception:
    pass


def _detect_command(args: list[str]) -> str | None:
    for token in args:
        if not token.startswith("-"):
            if token in {"run", "validate", "infer", "profile", "explain"}:
                return token
            return None
    return None


def _emit_json_error(command: str, message: str) -> None:
    if command == "run":
        payload: Any = blocked_report([message])
    elif command == "validate":
        payload = {"valid": False, "errors": [message]}
    else:
        payload = {"error": message}
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


class CribleGroup(typer.core.TyperGroup):
    def main(
        self,
        args: list[str] | tuple[str, ...] | None = None,
        prog_name: str | None = None,
        complete_var: str | None = None,
        standalone_mode: bool = True,
        windows_expand_args: bool = True,
        **extra: Any,
    ) -> Any:
        cli_args = list(args) if args is not None else sys.argv[1:]
        command = _detect_command(cli_args)
        json_mode = "--json" in cli_args
        try:
            result = super().main(
                args=args,
                prog_name=prog_name,
                complete_var=complete_var,
                standalone_mode=False,
                windows_expand_args=windows_expand_args,
                **extra,
            )
            code = result if isinstance(result, int) else 0
        except _EXIT_EXCEPTIONS as exc:
            code = int(getattr(exc, "exit_code", 0) or 0)
        except _CLICK_EXCEPTIONS as exc:
            code = 1
            message = exc.format_message() if hasattr(exc, "format_message") else str(exc)
            if json_mode and command in _JSON_COMMANDS:
                _emit_json_error(command or "", message)
            else:
                try:
                    exc.show(file=sys.stderr)
                except Exception:
                    print(f"Error: {message}", file=sys.stderr)
        except Exception as exc:
            code = 1
            message = str(exc) or exc.__class__.__name__
            if json_mode and command in _JSON_COMMANDS:
                _emit_json_error(command or "", message)
            else:
                print(f"Error: {message}", file=sys.stderr)

        if standalone_mode:
            raise SystemExit(code)
        return code


app = typer.Typer(
    cls=CribleGroup,
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_enable=False,
)


def _print_run_human(code: int, report: dict[str, Any], out_dir: str | Path) -> None:
    totals = report["totals"]
    if code == 0:
        print(
            f"Run ok: {totals['read']} read, {totals['accepted']} accepted, "
            f"{totals['rejected']} rejected; outputs in {out_dir}"
        )
        return
    stream = sys.stderr
    if report["status"] == "gate_failed":
        print("Run gate_failed: nothing was published", file=stream)
        for failure in report.get("gate_failures", []):
            print(f"  {failure}", file=stream)
    else:
        print("Run blocked: nothing was published", file=stream)
        for error in report.get("blocking_errors", []):
            print(f"  {error}", file=stream)
    print(
        f"  totals: {totals['read']} read, {totals['accepted']} accepted, "
        f"{totals['rejected']} rejected",
        file=stream,
    )


@app.command()
def run(
    contract: Path = typer.Option(..., "--contract"),
    input: list[str] = typer.Option(..., "--input"),
    out_dir: Path = typer.Option(Path("crible-out"), "--out-dir"),
    all_or_nothing: bool = typer.Option(False, "--all-or-nothing"),
    max_reject_rate: float | None = typer.Option(None, "--max-reject-rate"),
    threads: int | None = typer.Option(None, "--threads"),
    memory_limit: str = typer.Option("1GB", "--memory-limit"),
    temp_dir: Path | None = typer.Option(None, "--temp-dir"),
    delimiter: str = typer.Option(",", "--delimiter"),
    encoding: str = typer.Option("utf-8", "--encoding"),
    parquet: bool = typer.Option(False, "--parquet"),
    overwrite: bool = typer.Option(False, "--overwrite"),
    json_output: bool = typer.Option(False, "--json"),
) -> int:
    code, report = run_cli_command(
        contract_path=contract,
        inputs=input,
        out_dir=out_dir,
        all_or_nothing=all_or_nothing,
        max_reject_rate=max_reject_rate,
        threads=threads,
        memory_limit=memory_limit,
        temp_dir=temp_dir,
        delimiter=delimiter,
        encoding=encoding,
        parquet=parquet,
        overwrite=overwrite,
    )
    if json_output:
        sys.stdout.write(json.dumps(report, ensure_ascii=False) + "\n")
    else:
        _print_run_human(code, report, out_dir)
    return code


@app.command()
def validate(
    contract: Path = typer.Argument(...),
    json_output: bool = typer.Option(False, "--json"),
) -> int:
    code, payload = validate_contract_file(contract)
    if json_output:
        sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    elif code == 0:
        rule_count = sum(len(c["rules"]) for c in payload["columns"])
        print(
            f"Contract {payload['name']!r} is valid "
            f"({len(payload['columns'])} column(s), {rule_count} rule(s))"
        )
    else:
        for error in payload["errors"]:
            print(f"Invalid contract: {error}", file=sys.stderr)
    return code


@app.command()
def infer(inputs: list[str] = typer.Argument(...)) -> int:
    try:
        text = perform_infer(inputs)
    except (CribleError, ContractError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    sys.stdout.write(text)
    return 0


def _print_profile_human(data: dict[str, Any]) -> None:
    def show(title: str, lines: int, columns: dict[str, Any]) -> None:
        print(f"{title}: {lines} line(s)")
        for name, stats in columns.items():
            failures = stats["parse_failures"]
            print(
                f"  {name}: nulls={stats['nulls']} distinct={stats['distinct']} "
                f"min={stats['min']!r} max={stats['max']!r} "
                f"parse_failures={failures}"
            )

    for file_report in data["files"]:
        show(
            file_report["file"],
            file_report["lines"],
            file_report["columns"],
        )
    show("aggregate", data["aggregate"]["lines"], data["aggregate"]["columns"])


@app.command()
def profile(
    inputs: list[str] = typer.Argument(...),
    json_output: bool = typer.Option(False, "--json"),
) -> int:
    try:
        data = perform_profile(inputs)
    except (CribleError, ContractError) as exc:
        if json_output:
            sys.stdout.write(json.dumps({"error": str(exc)}, ensure_ascii=False) + "\n")
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return 1
    if json_output:
        sys.stdout.write(json.dumps(data, ensure_ascii=False) + "\n")
    else:
        _print_profile_human(data)
    return 0


def _print_explain_human(data: dict[str, Any]) -> None:
    status = "valid" if data["valid"] else "invalid"
    print(f"{data['file']} row {data['row']}: {status}")
    for column in data["columns"]:
        print(
            f"  {column['column']} ({column['type']}): raw={column['raw']!r} "
            f"typed={column['typed']!r} type_valid={column['type_valid']}"
        )
        for rule in column["rules"]:
            outcome = "passed" if rule["passed"] else "failed"
            print(f"    {rule['rule']}: {outcome} ({rule['message']})")


@app.command()
def explain(
    contract: Path = typer.Option(..., "--contract"),
    input_path: str = typer.Option(..., "--input"),
    row: int = typer.Option(..., "--row"),
    json_output: bool = typer.Option(False, "--json"),
) -> int:
    try:
        data = perform_explain(
            contract_path=contract, input_pattern=input_path, row_number=row
        )
    except (CribleError, ContractError) as exc:
        if json_output:
            sys.stdout.write(json.dumps({"error": str(exc)}, ensure_ascii=False) + "\n")
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return 1
    if json_output:
        sys.stdout.write(json.dumps(data, ensure_ascii=False) + "\n")
    else:
        _print_explain_human(data)
    return 0


def main() -> None:
    app()


if __name__ == "__main__":
    main()
