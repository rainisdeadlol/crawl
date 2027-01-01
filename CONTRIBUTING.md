# Contributing

## Setup

```bash
uv sync
make c-ext  # builds the C accelerators; without them their tests skip
uv run patchright install chromium
```

Python 3.12-3.14 is required (see the README). Dependencies are locked in `uv.lock`.

## Before opening a pull request

```bash
make check
```

This runs pytest with a coverage floor, ruff, import-linter contracts, the
repository hygiene gate (no private paths, names, or internal codenames in
tracked files) and the licensing policy gate (runtime dependencies stay inside
the Apache-2.0-compatible policy; GPL/AGPL-class code never ships; dev-only
licensed packages like PyMuPDF stay in the dev group). Tests use local fixtures
only and need no network access, except one live forge-archive test that
skips when the host refuses.

`verify/` and `bench/` are the maintainers' internal evaluation tooling, not
the product's scoring path; the published benchmark methodology lives in
[docs/benchmarks.md](docs/benchmarks.md).

### Adding a dependency

Check the license first. Permissive licenses (MIT, BSD, Apache-2.0, ISC, PSF)
are fine; LGPL works as an installed dependency but its code must never enter
a built artifact (the policy gate proves that from the artifacts); GPL, AGPL,
SSPL, BSL, Commons Clause, and unknown-license packages are rejected for
runtime dependencies. The licensing gate reads installed distribution
metadata, so it fails with the package name and the license it found.

## Conventions

- One funnel: build `CrawlResult` only in `schema.py` and `pipeline.py`.
- The public Python surface is `crawl.__all__` (the three entry points) plus
  `crawl.schema.CrawlRequest`/`CrawlResult`; the API-surface gates pin it.
- Add behavior behind a port and an adapter; keep the pipeline free of vendor code.
- No module-level mutable state in runtime modules.
- Add a test with each behavior change. A gate must have a seeded-failure test proving it bites.
- Keep docs in sync with `README.md`, `DESIGN.md`, and `SKILL.md`.
- Formatting is not enforced; `ruff check` is. Run `ruff format` on the files you touch and keep diffs scoped.

## Reporting a bug

Include the URL or a local fixture, the `CrawlRequest` fields, the full `errors` array from the result, and the output of `make check`.
