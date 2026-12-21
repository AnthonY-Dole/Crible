# CSV input and outputs

## Input resolution

- `--input` is repeatable. Each value is either a direct file path or a glob pattern (`*`, `?`, `[]`, `**` with recursive matching).
- Glob matches are sorted before processing; inputs keep the order of their `--input` flags.
- A pattern that matches nothing, a missing path, a directory, or the same input file listed twice is a blocking error (`exit 1`).
- Output paths preserve input subdirectories relative to the common input directory. Inputs `data/root.csv` and `data/nested/child.csv` write to `clean/root.csv` and `clean/nested/child.csv`.
- Two files with the same basename in different subdirectories are allowed (for example `a/orders.csv` and `b/orders.csv`); two inputs mapping to the same output path still block the run.

## CSV parsing rules

| Aspect | Behavior |
|--------|----------|
| Encoding | Default `utf-8`; UTF-8 BOM accepted. `--encoding` also accepts `utf-8-sig`, `utf8`, `latin-1`, `latin1`, `iso-8859-1`. Invalid byte sequences are blocking. |
| Delimiter | Default `,`; `--delimiter` accepts one character except CR/LF. |
| Quoting | Standard double quotes `"` with `""` escaping. Embedded newlines inside quoted fields are allowed. |
| Empty lines | Fully empty lines are ignored, both before the header and between data rows. Empty lines do not count as data rows. |
| Header | First non-empty record. Must contain exactly the contract column set: no missing, extra, duplicate, or empty/whitespace-only names. |
| Column order | The input header order may differ from the contract order and may differ between files in the same run. Output always follows contract order. |
| Empty cells | Empty cell (unquoted or `""`) is treated as `null`. |
| Header-only files | Valid: zero data rows, clean CSV contains only the header, rejected JSONL is empty (0 bytes). |
| Data row numbers | `row` in rejected JSONL and `explain` is 1-based over data rows, excluding the header and ignoring empty lines. |

### Blocking corruption

Any of the following blocks the **entire run**, even in multi-file runs where other files are valid; no outputs are published and the staging directory is deleted:

- empty file or missing header
- missing or extra header columns, duplicate or empty header names, schema mismatch
- wrong number of fields on a data row
- unclosed quote at end of file or elsewhere
- invalid character after a closing quote (for example `"1"x`)
- invalid encoding bytes
- CSV parser error or structural read error

To keep DuckDB strict, Crible reads with explicit `VARCHAR` columns and `strict_mode=true`, `ignore_errors=false`, and `null_padding=false`. It also runs a parallel strict count pre-scan before the deterministic single-threaded read, because DuckDB's single-threaded reader can silently drop a final record with an unclosed quote. Type conversion is gated by strict format checks so malformed values become explicit `type` errors rather than silent nulls.

### Error reporting per file

When DuckDB reports a read failure, Crible scans each input individually in the error path to pinpoint which files are corrupt and includes those filenames in `blocking_errors`. If the failure is not attributable to a specific CSV, a generic DuckDB error is reported.

## Output layout

For each input `<relative-path>`:

```text
<out-dir>/
├── clean/
│   ├── <relative-path>            # valid rows only, contract columns/order, raw values
│   │   # or <relative-stem>.parquet with --parquet (contract column types)
├── rejected/
│   └── <relative-path>.jsonl      # one JSON object per rejected row
└── report.json
```

### Clean CSV

- UTF-8, comma delimiter, standard double-quote escaping, header enabled.
- Header is always written, in contract column order, even when zero rows are accepted.
- Values are the original raw cell strings (leading zeros, `+5`, spaces, quotes, embedded newlines preserved). Null cells are written empty.
- Rows remain in input file order and row order.

### Clean Parquet (`--parquet`)

- Each clean file is written to `clean/<relative-stem>.parquet` instead of a CSV (for example `nested/orders.csv` becomes `nested/orders.parquet`).
- Columns follow contract order and use the contract DuckDB types: `string` → `VARCHAR`, `integer` → `BIGINT`, `number` → `DOUBLE`, `boolean` → `BOOLEAN`, `date` → `DATE`, `datetime` → `TIMESTAMPTZ`.
- Values are the validated typed values, not the raw strings: `001` becomes `1`, `true` becomes `true`, empty cells become `NULL`.
- Rows remain in input file order and row order. Files with zero accepted rows are still written as valid empty Parquet files with the contract schema.
- Two inputs in the same directory whose names map to the same `<relative-stem>.parquet` (for example `a/data.csv` and `a/data.tsv`) block the run with exit `1`.
- Rejected JSONL and `report.json` are unchanged.

### Rejected JSONL

One JSON object per line per rejected row, with **all** errors for that row:

```json
{"file":"orders.csv","row":3,"errors":[{"column":"email","rule":"regex","value":"not-an-email","message":"value does not match regex"},{"column":"amount","rule":"min","value":"-5","message":"value is less than min 0.0"},{"column":"status","rule":"in","value":"unknown","message":"value is not in the allowed list"}]}
```

| Field | Meaning |
|-------|---------|
| `file` | Input relative path |
| `row` | 1-based data row number (header and blank lines excluded) |
| `errors` | Ordered array of every error for the row: contract column order, then type error, then rules in contract order |
| `column` | Contract column name |
| `rule` | Rule name (`type` for invalid typed value, otherwise the contract rule name) |
| `value` | Original raw value, or `null` for null cells |
| `message` | Human-readable explanation |

Rule messages:

| Rule | Message |
|------|---------|
| `type` | `invalid <type> value` |
| `not_null` | `value must not be null` |
| `unique` | `duplicate value` |
| `in` | `value is not in the allowed list` |
| `regex` | `value does not match regex` |
| `max_length` | `value length exceeds max_length N` |
| `min` | `value is less than min <value>` |
| `max` | `value is greater than max <value>` |

A file with zero rejected rows gets an empty (0-byte) `.jsonl` file.

### Report

`report.json` is written only when outputs are published. With `--json`, the same report is printed to stdout for every status.

```json
{
  "status": "ok",
  "contract": "orders",
  "files": [
    {"file": "orders.csv", "input": "/abs/orders.csv", "read": 5, "accepted": 2, "rejected": 3}
  ],
  "totals": {"read": 5, "accepted": 2, "rejected": 3},
  "reject_rate": 0.6,
  "rejections_by_rule": {"regex": 1, "min": 1, "in": 1, "unique": 1, "not_null": 1, "type": 1},
  "blocking_errors": [],
  "gate_failures": []
}
```

- `status`: `ok`, `gate_failed`, or `blocked`.
- `files`: one entry per input in `--input` order, including header-only files with zero counts.
- `totals`: global row counts (`read = accepted + rejected`).
- `reject_rate`: `rejected / read` or `0.0` when `read == 0`.
- `rejections_by_rule`: counts error entries, not rows; keys with zero errors are omitted.
- `blocking_errors`: list of blocking messages for `blocked`.
- `gate_failures`: list of gate messages for `gate_failed`.

## Quality gates

Both gates apply to the entire run:

- `--all-or-nothing`: fails if `totals.rejected > 0`.
- `--max-reject-rate R`: fails if `reject_rate > R`, with `0 <= R <= 1`. `R = 0` fails when any row is rejected. With zero rows read, the reject rate is `0.0` and passes.

On gate failure: exit `2`, `status = gate_failed`, nothing is published, and the staging directory is removed. With `--json`, the full report is still printed to stdout.

## Atomicity and cleanup

1. `--out-dir` is checked first. If it exists (even empty or as a file), the run is refused with exit `1` before reading data, unless `--overwrite` is set.
2. Options, contract, headers, and CSV validity are checked before any output directory is created.
3. Gates are evaluated before staging.
4. Outputs are written into a temporary directory created in the same parent directory as `--out-dir`, so publish is a single same-filesystem `os.rename`.
5. If anything fails during output writing, the staging directory is deleted and nothing is published.
6. `--out-dir` is checked again just before publishing; existing directories are never overwritten unless `--overwrite` is set. With `--overwrite`, the old directory is renamed aside, the staging directory is renamed into place, and only then is the old directory deleted; if the swap fails, the old directory is restored.
7. The DuckDB connection is in-memory and closed after the run; no persistent database is stored between runs.
