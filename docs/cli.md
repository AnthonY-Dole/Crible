# CLI reference

Entry point: `crible` (also available as `python -m crible`). Built with Typer; CLI usage errors exit with code `1` rather than Click's default `2`.

## Exit codes

| Code | Meaning |
|------|---------|
| `0` | Success: a run completed and published outputs (even with rejected rows), or a non-run command succeeded |
| `1` | Blocking error: invalid contract, schema/header problem, corrupt CSV, I/O error, existing `--out-dir`, invalid option value, unknown option, or missing argument |
| `2` | Quality gate failed during `run` (`--all-or-nothing` or `--max-reject-rate`); nothing is published |

With `--json` on `run`, `validate`, `profile`, or `explain`, stdout contains only valid JSON — including on errors and usage errors. Human-oriented messages go to stderr in non-JSON mode.

## `crible run`

Validate one or more CSV inputs against a contract and publish outputs atomically.

```bash
crible run --contract orders.yaml --input "data/*.csv" --out-dir out \
  [--all-or-nothing] [--max-reject-rate 0.02] \
  [--threads N] [--memory-limit 1GB] [--temp-dir PATH] \
  [--delimiter ,] [--encoding utf-8] [--parquet] [--overwrite] [--json]
```

| Option | Default | Notes |
|--------|---------|-------|
| `--contract PATH` | required | YAML contract loaded on this run |
| `--input PATTERN` | required, repeatable | File path or glob (`*`, `?`, `[]`, `**`); matches sorted for deterministic order. A pattern matching nothing is blocking. |
| `--out-dir PATH` | `crible-out` | Must not already exist (even as an empty directory), unless `--overwrite` is set. Parent directories are created on publish. |
| `--all-or-nothing` | disabled | Any rejected row in the whole run makes the gate fail (exit `2`, nothing published). |
| `--max-reject-rate R` | disabled | Finite number in `[0, 1]`. The global run reject rate `rejected / total > R` fails the gate. `R=0` fails on any rejected row. |
| `--threads N` | available CPU cores | Positive integer passed to DuckDB. |
| `--memory-limit VALUE` | `1GB` | Passed to DuckDB (for example `256MB`, `2GB`). |
| `--temp-dir PATH` | system temp directory | Directory passed to DuckDB for spilling; created if missing. |
| `--delimiter CHAR` | `,` | Single character, cannot be a line break. |
| `--encoding NAME` | `utf-8` | `utf-8`/`utf-8-sig`/`utf8` (BOM accepted) or `latin-1`/`latin1`/`iso-8859-1`. Unsupported encodings exit `1`. |
| `--parquet` | disabled | Write clean outputs as `<stem>.parquet` with contract types instead of CSV. Rejected outputs stay JSONL. |
| `--overwrite` | disabled | Replace an existing `--out-dir` with an atomic swap only after new outputs are staged; the old directory is preserved on failure. |
| `--json` | disabled | Print only the report JSON to stdout. |

Behavior:

- Default mode publishes clean and rejected outputs and exits `0`, even when rows were rejected.
- With `--parquet`, clean outputs are typed Parquet files (`clean/<relative-stem>.parquet`); by default they are raw-value CSV files.
- On gate failure, `status` is `gate_failed`, exit code is `2`, and nothing is published.
- On blocking error, `status` is `blocked`, exit code is `1`, and nothing is published.
- Without `--json`, success prints a one-line summary with output location; gate/blocking failures print reasons and totals to stderr.
- Every data row is processed by DuckDB; Python only orchestrates.

### Run report schema

```json
{
  "status": "ok",
  "contract": "orders",
  "files": [
    {
      "file": "orders.csv",
      "input": "/abs/path/orders.csv",
      "read": 5,
      "accepted": 2,
      "rejected": 3
    }
  ],
  "totals": {"read": 5, "accepted": 2, "rejected": 3},
  "reject_rate": 0.6,
  "rejections_by_rule": {"regex": 1, "min": 1, "in": 1, "unique": 1, "not_null": 1, "type": 1},
  "blocking_errors": [],
  "gate_failures": []
}
```

| Field | Meaning |
|-------|---------|
| `status` | `ok`, `gate_failed`, or `blocked` |
| `contract` | Contract name, or `null` if the contract could not be loaded |
| `files` | Per-input metadata in input order: relative input path, resolved input path, read/accepted/rejected counts |
| `totals` | Global read/accepted/rejected row counts |
| `reject_rate` | `rejected / read`, or `0.0` when no rows were read |
| `rejections_by_rule` | Count of **error entries** per rule (one row may contribute multiple errors); only non-zero keys are present |
| `blocking_errors` | Human-readable blocking errors for `blocked` status |
| `gate_failures` | Human-readable gate messages for `gate_failed` status |

When blocked or gate-failed, the report is not written to disk; use `--json` to receive it on stdout.

## `crible validate`

Validate a contract alone without touching CSV files.

```bash
crible validate CONTRACT [--json]
```

- Exit `0` for valid contracts, `1` for invalid or unreadable contracts.
- JSON output includes `valid`, `name`, `columns` (with rules and normalized values), and `errors`.
- Human output prints the contract name, column count, and rule count, or errors to stderr.

## `crible infer`

Print a draft YAML contract to stdout. No files are written.

```bash
crible infer INPUT...
```

- Accepts one or more file paths or globs; globs are expanded and sorted.
- All files must have identical headers in the **same order**; otherwise exit `1`.
- Uses a DuckDB sample of at most 10,000 rows.
- Column type preference: `boolean`, `integer`, `number`, `date`, `datetime`, `string`. A column is assigned the first candidate type for which every non-null sampled value is valid; all-null columns become `string`.
- `not_null` is added only when the sample has at least one non-null value and zero nulls.
- The draft uses the long YAML format, named from the first input file's stem (or `inferred`).

Example:

```yaml
name: orders
columns:
- name: id
  type: integer
  rules:
  - not_null
- name: note
  type: string
```

## `crible profile`

Compute per-file and aggregate statistics without writing files.

```bash
crible profile INPUT... [--json]
```

- Inputs must share the same set of column names; column order may differ between files.
- For each column: `lines`, `nulls`, `distinct`, lexical raw `min`/`max` over non-null values, and `parse_failures` for each candidate type (`string`, `integer`, `number`, `boolean`, `date`, `datetime`).
- `string` always reports `0` parse failures.
- `distinct` counts distinct raw non-null strings.
- Aggregate statistics pool all files; `distinct`, `min`, and `max` are global.

JSON shape:

```json
{
  "files": [
    {
      "file": "a.csv",
      "input": "/abs/path/a.csv",
      "lines": 3,
      "columns": {
        "id": {
          "lines": 3,
          "nulls": 1,
          "distinct": 2,
          "min": "1",
          "max": "2",
          "parse_failures": {"string": 0, "integer": 0, "number": 0, "boolean": 3, "date": 3, "datetime": 3}
        }
      }
    }
  ],
  "aggregate": {
    "lines": 3,
    "columns": {
      "id": {
        "lines": 3,
        "nulls": 1,
        "distinct": 2,
        "min": "1",
        "max": "2",
        "parse_failures": {"string": 0, "integer": 0, "number": 0, "boolean": 3, "date": 3, "datetime": 3}
      }
    }
  }
}
```

Without `--json`, a readable text summary is printed. Errors exit `1`; with `--json` an error object `{"error": "..."}` is printed to stdout.

## `crible explain`

Explain whether one data row passes every rule, without writing files.

```bash
crible explain --contract CONTRACT --input FILE --row N [--json]
```

| Option | Notes |
|--------|-------|
| `--contract PATH` | YAML contract |
| `--input FILE` | Exactly one input file; a glob must resolve to one file |
| `--row N` | 1-based data row number (header excluded, blank lines ignored); must be `>= 1` and within range |
| `--json` | Emit JSON to stdout |

JSON output:

```json
{
  "file": "orders.csv",
  "row": 2,
  "valid": false,
  "columns": [
    {
      "column": "amount",
      "type": "number",
      "raw": "-3",
      "typed": "-3.0",
      "type_valid": true,
      "rules": [
        {"rule": "min", "parameters": 0.0, "passed": false, "message": "value is less than min 0.0"}
      ]
    }
  ],
  "errors": [
    {"column": "amount", "rule": "min", "value": "-3", "message": "value is less than min 0.0"}
  ]
}
```

- `raw` is the original cell value (or `null`).
- `typed` is the typed value rendered as text, or `null` when the type is invalid or the cell is null.
- `type_valid` is `false` for non-null values that fail the declared type.
- Every declared rule is listed with `passed` and a message (`passed` or the rejection message).
- `errors` contains the same rejection objects used in rejected JSONL.
- Invalid contracts, multiple files, corrupt CSVs, and out-of-range rows exit `1`. With `--json`, errors are returned as `{"error": "..."}`.

## `--json` usage errors

If a recognized JSON-capable command is invoked with `--json` and Click/Typer rejects the usage (missing option, invalid numeric value, unknown option), Crible writes a single JSON document to stdout and exits `1`:

- `run` → blocked report with the usage error in `blocking_errors`
- `validate` → `{"valid": false, "errors": ["..."]}`
- `profile` / `explain` → `{"error": "..."}`

No extra prose is written to stdout in JSON mode.
