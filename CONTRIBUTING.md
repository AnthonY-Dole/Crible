# Contributing to Crible

Thanks for helping improve Crible.

## Development setup

Requirements: Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run pytest -q
```

Docker image and benchmark:

```bash
make build
make bench-quick
```

## Pull requests

1. Fork the repository and create a branch from `main`.
2. Keep the change focused and add or update tests when behavior changes.
3. Run `uv run pytest -q` before opening the PR.
4. Update the docs if you change CLI options, contracts, or output formats.
5. Open a pull request against `main` and describe what changed and why.

CI runs the test suite on every push and tag. New rules or output formats should include tests and matching documentation.

Please report security issues privately instead of opening a public issue.
