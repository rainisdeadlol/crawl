test:
	uv run pytest -q --cov=crawl --cov-fail-under=85 --cov-precision=2

lint:
	uv run ruff check crawl tests bench verify
	uv run lint-imports .importlinter

readme-check:
	python3 verify/check_readme.py --root . README.md CHANGELOG.md CODE_OF_CONDUCT.md CONTRIBUTING.md DESIGN.md SECURITY.md AGENTS.md SKILL.md ACKNOWLEDGMENTS.md docs/benchmarks.md docs/gallery.md docs/evidence.md docs/monitor.md docs/ROADMAP.md docs/CONTRACT.md references/examples.md references/technical-details.md

check: test lint readme-check

c-ext:
	bash bench/build_c.sh
