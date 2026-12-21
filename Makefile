.PHONY: build test bench-quick bench clean

build:
	docker build -t crible:latest .

test:
	uv run pytest

bench-quick:
	uv run python scripts/bench.py --small-files 100 --large-files 2 --rows-per-large 1000

bench:
	uv run python scripts/bench.py

clean:
	rm -rf out/result
