# Agent notes

Repository instructions for coding agents. [SKILL.md](SKILL.md) is a reusable
workflow for using crawl, loaded on demand when a task needs crawling; it ships
its own references and validator.

Use [SKILL.md](SKILL.md) for supported CLI and API calls. Use [README.md](README.md) for install and setup.

## Invariants

- One funnel: `CrawlResult` is built only in `schema.py` and `pipeline.py`.
- No module-level mutable state in runtime modules.
- Adapters implement ports; the pipeline depends on ports.
- Tests use local fixtures and no external network.

## Verification

Run `make check` after every change. It runs the test suite with a coverage
floor, ruff and import-linter contracts; the repository hygiene gate and the
licensing policy gate are part of the test suite.
