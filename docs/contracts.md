# Contract reference

A Crible contract is a YAML document read fresh on every run. It defines a name and an ordered list of columns. All contract validation happens before any CSV is read; an invalid contract blocks the run.

## Top-level structure

| Key | Required | Meaning |
|-----|----------|---------|
| `name` | yes | Non-empty, non-whitespace contract name |
| `columns` | yes | Non-empty mapping (compact format) or list (long format) |

Unknown top-level keys, unknown column keys, duplicate YAML keys, invalid YAML, and non-mapping roots are rejected.

## Compact format (recommended)

`columns` is a mapping from column name to either a bare type string or a list starting with the type followed by rules:

```yaml
name: orders
columns:
  id: [integer, not_null, unique]
  email: [string, not_null, {regex: "^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$"}]
  amount: [number, {min: 0}]
  status: [string, {in: [paid, pending, refunded]}]
  note: string
```

- Column names are the mapping keys: they must be non-empty, non-whitespace strings and unique (YAML duplicate keys are rejected).
- The first list element is the column type.
- Rules without parameters are bare strings: `not_null`, `unique`.
- Rules with parameters are single-key mappings: `{regex: "..."}`, `{min: 0}`, `{max: 10}`, `{in: [...]}`, `{max_length: 100}`.
- A column with no rules may be written as `note: string` or `note: [string]`.
- Flow mappings may omit braces in YAML (`regex: x`), but braces are recommended for clarity.
- The declared order of columns is the output column order.

## Long format

`columns` is a list of mappings with keys `name`, `type`, and optional `rules`:

```yaml
name: orders
columns:
  - name: id
    type: integer
    rules:
      - not_null
      - unique
  - name: amount
    type: number
    rules:
      - min: 0
```

Both formats produce the same internal model and can be mixed across runs, not within the same contract. Rules on a column are stored in their declared order and errors follow that order.

## Types

Type validation is strict: there is no trimming, no locale handling, and no silent coercion.

| Type | Accepted | Rejected examples |
|------|----------|-------------------|
| `string` | Any Unicode text, preserved byte-for-character as read | — |
| `integer` | `[+-]?[0-9]+` within signed 64-bit `BIGINT` range | `1.0`, `1 000`, `1_000`, ` 1`, `1 `, `9223372036854775808` |
| `number` | Decimal with optional sign, point, and exponent; must be finite | `NaN`, `Inf`, `1,5`, spaces, `1.`, `1e999`, `1_000` |
| `boolean` | Exactly `true` or `false` | `True`, `TRUE`, `1`, `0`, `yes`, ` true` |
| `date` | ISO `YYYY-MM-DD`, valid calendar date, year not `0000` | `2024-02-30`, `2024-1-1`, `0000-01-01` |
| `datetime` | ISO `YYYY-MM-DDTHH:MM:SS`, optional fractional seconds and optional `Z` or `±HH:MM` offset | Date only, `24:00:00`, offset `+24:00`, year `0000`, space separator |

Exact patterns used by both contract parsing and DuckDB validation:

```text
integer:  [+-]?[0-9]+
number:   [+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?
date:     [0-9]{4}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12][0-9]|3[01])
datetime: <date>T(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9](?:\.[0-9]+)?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])?
```

### Empty cells and nulls

- An empty cell (unquoted empty or `""`) is `null`.
- Output CSV preserves raw values for valid rows; null cells are written empty.
- `not_null` rejects null. All other rules ignore null values.
- A non-null value with an invalid type receives a `type` error **and** fails the other applicable rules (for example `min` or `in`) because Crible never treats a malformed value as a valid null.

## Rules

| Rule | Applicable types | Parameter | Semantics |
|------|------------------|-----------|-----------|
| `not_null` | All | None | Reject null values |
| `unique` | All | None | Non-null values must be unique **within each input file**, compared on raw values independently of typing and other rules. The first occurrence in file row order is kept for uniqueness; later occurrences get a `unique` error even if the first row was rejected for another reason. |
| `in` | All | Non-empty list of typed values | Typed value must be in the list. Strings compare exactly and case-sensitively. |
| `regex` | `string` only | String pattern | Full match (`fullmatch`) against the raw value using DuckDB's RE2 engine. |
| `max_length` | `string` only | Non-negative integer | `length(raw) <= max_length` counted in Unicode characters. |
| `min` / `max` | `integer`, `number`, `date`, `datetime` | Value of the same type | Inclusive lower/upper bounds on the typed value. |

Rules are subject to contract validation:

- Each rule name may appear at most once per column.
- A rule must be applicable to the column type (for example `regex` on an `integer` column is invalid).
- `regex` must be a string that compiles.
- `max_length` must be a non-negative integer (booleans are rejected).
- `in` must be a non-empty list; entries must match the column type. Null entries are rejected.
- `min`/`max` values must match the column type; `min > max` is rejected.
- YAML dates and timestamps are accepted as native YAML values or ISO strings for `date`/`datetime` rule parameters.
- Number rule parameters are stored as finite floats; integer rule parameters must be within `BIGINT` range.

### Null handling summary

| Rule | Null cell | Non-null malformed type |
|------|-----------|-------------------------|
| `not_null` | Error `not_null` | Fails only if type error is also reported |
| `unique` | Ignored | Participates using its raw string |
| `in` | Ignored | Error `in` in addition to `type` |
| `regex` | Ignored | Not applicable unless `string` (strings are never mistyped) |
| `max_length` | Ignored | Not applicable unless `string` |
| `min` / `max` | Ignored | Error in addition to `type` |

## Validation workflow

Use `crible validate CONTRACT` to check only the contract:

```bash
crible validate orders.yaml
crible validate orders.yaml --json
```

On success `validate` exits `0` (or prints `{"valid": true, ...}` with `--json`). Invalid YAML, structure, types, rule applicability, or parameter values exit `1` with the error list.

```json
{
  "valid": true,
  "name": "orders",
  "columns": [
    {"name": "id", "type": "integer", "rules": [{"rule": "not_null", "value": null}, {"rule": "unique", "value": null}]}
  ],
  "errors": []
}
```

For an invalid contract:

```json
{"valid": false, "errors": ["unknown top-level key(s): extra"]}
```

## Error naming during runs

During `crible run`, rejection errors use rule names matching the contract (`not_null`, `unique`, `in`, `regex`, `max_length`, `min`, `max`) plus `type` for a value that does not satisfy its declared type. A single row can produce multiple error entries across columns and rules.
