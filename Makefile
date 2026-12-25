.PHONY: setup lint typecheck test check frozen run results demo

setup:
	uv sync

lint:
	uv run ruff check .
	uv run ruff format --check .

typecheck:
	uv run mypy

test:
	uv run pytest

check: lint typecheck test

frozen:  ## confirm the test material and the translators have not changed
	uv run policyc frozen

run:  ## every model run; needs Ollama, and carries on where it stopped
	uv run policyc run --minutes 30

results: frozen  ## score the stored model answers and rewrite every published number
	uv run policyc report

demo:  ## prose to an enforced decision, offline, from recorded answers
	uv run policyc demo
