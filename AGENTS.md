# Repository Guidelines

## Project Structure

Optothermal Processing stages laboratory measurement CSVs into Parquet, builds per-chip experiment histories, extracts metrics, and produces scientific figures. `src/core/` handles staging and histories, `src/models/` defines Pydantic schemas, `src/derived/` implements metric extraction, and `src/plotting/` contains reusable plotting code. The Typer CLI lives in `src/cli/`, with commands in `src/cli/commands/`.

Keep standalone analyses in `scripts/` and consult `scripts/CATALOG.md` for existing examples. `config/` holds procedure schemas and pipeline and plot presets. `assets/` contains bundled fonts, `docs/` holds contributor references, and `tests/` contains pytest tests. Lab data under `data/` is tracked with DVC.

## Setup and Development Commands

Run these commands from the repository root. The package requires Python 3.11 or newer.

- `uv venv --python 3.11` creates a virtual environment for a fresh checkout.
- `uv pip install --python .venv/bin/python -e '.[dev]'` installs the editable package, `biotite` CLI, and pytest.
- `.venv/bin/biotite --help` checks CLI command discovery.
- `.venv/bin/biotite full-pipeline` stages CSVs, builds chip histories, and derives metrics from local lab data.
- `.venv/bin/biotite validate-manifest` checks the staged manifest. Use `.venv/bin/biotite plot-ivg 67 --auto` to smoke-test gate-sweep plotting when chip 67 data is available.

## Coding Style and Naming

Use four-space indentation, `snake_case` for Python modules and functions, and `PascalCase` for classes. Use `@cli_command` for new CLI plugins and kebab-case command names. Use Polars for dataframe operations and `read_measurement_parquet()` from `src/core/utils.py` to load staged measurements. Use `PlotConfig` for standard plot paths and styling, then visually inspect regenerated figures after plotting changes.

## Testing

Run `.venv/bin/python -m pytest tests/ -v` for the full suite. For extractor changes, start with `.venv/bin/python -m pytest tests/derived/test_extractors.py -v`. Name pytest modules and functions `test_*.py` and `test_*`, respectively. Add focused regression coverage for changed behavior and use pytest fixtures such as `tmp_path` for filesystem tests.

## Commits and Pull Requests

Use a concise, specific commit subject. History includes plain descriptions and prefixes such as `fix(cli): resolve default paths in CLIConfig`. In the pull request, summarize the behavior change, list verification commands, and link any related issue. Attach a representative figure for visual changes and include the chip and sequence needed to reproduce it.
