# Crible

[![CI](https://github.com/AnthonY-Dole/Crible/actions/workflows/ci.yml/badge.svg)](https://github.com/AnthonY-Dole/Crible/actions/workflows/ci.yml)

**Strict, fast CSV validation against a YAML contract — powered by DuckDB.**

Crible reads one or more CSV files, validates every row against a contract supplied at runtime, and publishes three artifacts in a single atomic operation:

- **clean CSV** — valid rows, reduced to the contract columns in contract order, with their original raw values;
- **rejected JSONL** — one JSON object per rejected row, listing every failed rule and why;
- **run report** — a JSON report with per-file and global counts, rule rejection totals, and blocking errors.

The contract is never compiled into the binary or hard-coded. DuckDB is the only engine for reading, typing, validation, deduplication, counting, and writing data; Python only orchestrates the CLI, parses the contract, pre-checks headers, builds SQL, manages temporary files, and writes the report. No data row is ever fetched or looped over in Python.

## Quick start

Requirements: Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
# Install the CLI globally
uv tool install .

# Or use pipx
pipx install .
```

Try the bundled example:

```bash
crible run \
  --contract examples/orders.yaml \
  --input "examples/*.csv" \
  --out-dir /tmp/crible-example-out \
  --json
```

`examples/orders.yaml` uses the compact contract format:

```yaml
name: orders
columns:
  id: [integer, not_null, unique]
  email: [string, not_null, {regex: "^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$"}]
  amount: [number, {min: 0}]
  status: [string, {in: [paid, pending, refunded]}]
```

The example has 5 rows: 2 valid and 3 rejected. The run exits `0` (rejected rows are normal output unless a quality gate is enabled) and publishes:

```text
/tmp/crible-example-out/
├── clean/
│   └── orders.csv
├── rejected/
│   └── orders.csv.jsonl
└── report.json
```

Each rejected row gets every error that applies:

```json
{"file":"orders.csv","row":3,"errors":[{"column":"email","rule":"regex","value":"not-an-email","message":"value does not match regex"},{"column":"amount","rule":"min","value":"-5","message":"value is less than min 0.0"},{"column":"status","rule":"in","value":"unknown","message":"value is not in the allowed list"}]}
```

## Features

- **Runtime YAML contracts** in two formats: compact column map (recommended) and long list-of-mappings format (fully supported).
- **Strict typing with no silent coercion**: `string`, `integer`, `number`, `boolean`, `date`, `datetime`.
- **CSV or Parquet clean output**: clean files are CSV by default; `--parquet` writes `<stem>.parquet` with the contract column types and validated typed values instead. Rejected files stay JSONL.
- **Validation rules**: `not_null`, `unique` (per input file, raw values, first occurrence wins), `in`, `regex` (full match), `max_length` (Unicode characters), inclusive `min`/`max`.
- **Strict CSV reading**: repeated inputs and globs resolved deterministically, UTF-8 with BOM and Latin-1, configurable single-character delimiter, quoted fields with embedded newlines, blank lines ignored, strict header checks.
- **All-or-nothing corruption handling**: a missing header, wrong field count, unclosed quote, invalid character after a closing quote, invalid encoding, or schema mismatch blocks the entire run.
- **Quality gates**: `--all-or-nothing` and `--max-reject-rate R` evaluate the whole run; on failure nothing is published and exit code is `2`.
- **Atomic publishing**: outputs are staged in a temporary directory next to `--out-dir` and published with one atomic rename. Existing output directories are never overwritten unless `--overwrite` is set, in which case the old directory is swapped out only after the new outputs are fully staged.
- **Inspection tools**: `validate`, `infer`, `profile`, and `explain` — all DuckDB-driven and available without writing files.
- **Performance controls**: one in-memory DuckDB connection per run with `--threads`, `--memory-limit`, and `--temp-dir`.
- **Automation-friendly**: `--json` keeps stdout pure JSON, even on failures; structured exit codes `0` / `1` / `2`.
- **Ready to run anywhere**: one-shot Docker image (no daemon required), Makefile targets, benchmark script, and pytest suite.

## Documentation

| Document | What you will find |
|----------|--------------------|
| [Contract reference](docs/contracts.md) | Both YAML formats, strict type grammars, every rule, null behavior, and contract error cases |
| [CLI reference](docs/cli.md) | Every command and option, JSON schemas, human output, and exit codes |
| [CSV and outputs](docs/csv-and-outputs.md) | CSV parsing rules, corruption cases, output layout, rejected JSONL, and report schema |
| [Architecture](docs/architecture.md) | Module responsibilities, run pipeline, DuckDB boundary, and performance design |
| [Development](docs/development.md) | Local setup, tests, benchmark, Make targets, Docker, and packaging |

## Commands at a glance

| Command | Purpose |
|---------|---------|
| `crible run` | Validate CSV inputs against a contract and publish clean/rejected outputs plus a report |
| `crible validate CONTRACT [--json]` | Validate a YAML contract by itself |
| `crible infer INPUT...` | Print a draft contract inferred from a sample (types and `not_null`) |
| `crible profile INPUT... [--json]` | Compute per-file and aggregate column statistics and parse failures |
| `crible explain --contract C --input FILE --row N [--json]` | Explain every rule result for one data row without writing files |

Run `crible <command> --help` for the complete option list, or read the [CLI reference](docs/cli.md).

### Common `run` options

```bash
crible run --contract orders.yaml --input "data/*.csv" --out-dir out \
  [--all-or-nothing] [--max-reject-rate 0.02] \
  [--threads N] [--memory-limit 1GB] [--temp-dir PATH] \
  [--delimiter ,] [--encoding utf-8] [--parquet] [--overwrite] [--json]
```

| Option | Default | Description |
|--------|---------|-------------|
| `--contract PATH` | required | YAML contract read for this run |
| `--input PATTERN` | required, repeatable | File path or glob; matches are sorted deterministically |
| `--out-dir PATH` | `crible-out` | Output directory; must not already exist unless `--overwrite` is set |
| `--all-or-nothing` | off | Fail with exit `2` if any row is rejected |
| `--max-reject-rate R` | off | Fail with exit `2` if `rejected / total > R` (global, `0 <= R <= 1`) |
| `--threads N` | available cores | DuckDB thread count |
| `--memory-limit VALUE` | `1GB` | DuckDB memory limit |
| `--temp-dir PATH` | system temp dir | DuckDB spill directory |
| `--delimiter CHAR` | `,` | Single-character input delimiter |
| `--encoding NAME` | `utf-8` | `utf-8` (BOM accepted) or `latin-1` |
| `--parquet` | off | Write clean outputs as typed Parquet files instead of CSV |
| `--overwrite` | off | Atomically replace an existing `--out-dir` after the new outputs are staged |
| `--json` | off | Print only the JSON report to stdout |

## Outputs and exit codes

```text
out/
├── clean/
│   └── <relative-path>            # UTF-8 CSV, contract column order, raw values
│       # or <relative-stem>.parquet with --parquet (contract column order and types)
├── rejected/
│   └── <relative-path>.jsonl      # one JSON object per rejected row
└── report.json
```

Input subdirectories are preserved under `clean/` and `rejected/`, relative to the common input directory. For example, inputs `data/root.csv` and `data/nested/child.csv` produce `clean/root.csv` and `clean/nested/child.csv`.

| Exit code | Meaning |
|-----------|---------|
| `0` | Run succeeded (even with rejected rows), or non-run command succeeded |
| `1` | Blocking error: invalid contract, schema/header mismatch, corrupt CSV, I/O error, existing `--out-dir`, or CLI usage error |
| `2` | Quality gate failed (`--all-or-nothing` or `--max-reject-rate`); nothing published |

A run that is blocked or fails a gate publishes nothing and removes its temporary staging directory. With `--json`, the report is still written to stdout so callers can inspect `status` (`ok`, `gate_failed`, or `blocked`) and the error lists. See [CSV and outputs](docs/csv-and-outputs.md) for full schemas.

## Docker

The `./crible` wrapper runs the Docker image for you with your UID, the current directory mounted at `/work`, a read-only root filesystem, no network, dropped capabilities, and CPU/RAM/process limits. It builds the image automatically on first use.

```bash
# Build the image once (also done automatically by ./crible if missing)
make build

# Run from the project directory with ordinary relative paths
./crible run --contract examples/orders.yaml --input 'examples/*.csv' --out-dir out/result --overwrite
```

### Production and orchestration

Crible is a one-shot CLI: no server or daemon stays running. Build and push the image once, then let your scheduler (cron, CI/CD, Airflow, Kubernetes Job) run it when needed:

```bash
docker run --rm \
  --user "$(id -u):$(id -g)" \
  --read-only --tmpfs /tmp \
  --cap-drop ALL --security-opt no-new-privileges:true \
  --network none \
  --volume /srv/crible:/work --workdir /work \
  registry.example.com/crible:latest \
  run --contract contracts/orders.yaml --input "incoming/*.csv" \
  --out-dir out/orders --overwrite --json
```

For cron, call the same `docker run` line; for Airflow use a `BashOperator` or `DockerOperator` with the same arguments. Each invocation is isolated and exits with `0` (success), `1` (blocking error), or `2` (quality gate failed).

## Make

```bash
make build       # build the Docker image
make test        # run the pytest suite
make bench-quick # quick benchmark
make bench       # full benchmark
make clean       # remove ./out/result
```

## Performance

Crible keeps Python out of the data path and pushes scanning, typing, validation, error aggregation, and writing down to DuckDB. Clean CSV output uses batched partitioned `COPY` (single-threaded to preserve row order), rejected JSONL files are only written by DuckDB when a file actually has rejections, and strict corruption validation runs as a parallel pre-scan before the deterministic pass.

Reference benchmark (`uv run python scripts/bench.py`) with 10,003 input files and 110,000 rows: about **8.8 seconds**, ~12,500 rows/s, peak child RSS ~282 MiB on the reference machine. See [Architecture](docs/architecture.md#performance) for the full pipeline and design trade-offs.

## Development and tests

```bash
uv sync
uv run pytest
uv run python scripts/bench.py --small-files 100 --large-files 2 --rows-per-large 1000
```

The suite currently has 179 tests covering contract validation, every rule and type, strict CSV corruption, multi-file blocking, gates, exit codes, JSON-only output, atomic publishing, overwrite safety, DuckDB option forwarding, Parquet output, and smoke tests for all commands.

See [CONTRIBUTING.md](CONTRIBUTING.md) to open a pull request.

## Known limitations

- Contract regexes are checked syntactically with Python `re`, while execution uses DuckDB's RE2 engine. RE2-incompatible constructs (for example lookaround or backreferences) can pass `validate` and then block at runtime.
- The strict DuckDB CSV reader accepts a bare `"` inside an unquoted field as a literal character rather than reporting a parse error.
- `profile` reports lexical `min`/`max` over raw non-null strings; use `infer` or typed validation when you need typed bounds.
