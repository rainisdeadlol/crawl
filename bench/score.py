import json
import sys
from pathlib import Path

SCORED_FIELDS = (
    "text",
    "title",
    "links",
    "images",
    "metadata",
    "json_ld",
    "raw_html",
    "tables",
    "date",
    "iframes",
    "links_meta",
    "image_variants",
    "citations",
    "markdown",
)
REGRESSION_FIXTURES = (
    "article_basic",
    "article_with_jsonld",
    "article_with_tables",
    "github_repo",
    "pricing_page",
    "documentation_page",
    "static_page",
    "youtube_embed",
    "youtube_stub",
    "challenge_page",
    "empty_page",
    "large_page",
    "pdf_sample",
)
RICHER_FIXTURES = (
    "srcset_lazy_page",
    "tables_span_page",
    "jsonld_graph_microdata",
    "tweet_embed_page",
    "shadow_dom_page",
    "social_rehydration_page",
    "iframe_rich_page",
    "metadata_rich_page",
    "spa_delay_page",
)
FIXTURES = REGRESSION_FIXTURES + RICHER_FIXTURES
_FIELDS_N = len(SCORED_FIELDS)


def present(value: object) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, dict)):
        return len(value) > 0
    return bool(value)


def score(payload: object) -> list[tuple[str, int, float]]:
    if not isinstance(payload, dict) or not isinstance(payload.get("rows"), list):
        raise ValueError('input must be a JSON object with a "rows" list')
    by_fixture: dict[str, dict] = {}
    for row in payload["rows"]:
        if not isinstance(row, dict):
            raise ValueError("each row must be a JSON object")
        name = row.get("fixture")
        fields = row.get("fields")
        if not isinstance(name, str) or name not in FIXTURES:
            raise ValueError(f"unknown fixture: {name!r}")
        if name in by_fixture:
            raise ValueError(f"duplicate fixture: {name}")
        if not isinstance(fields, dict):
            raise ValueError(f"{name}: fields must be a JSON object")
        by_fixture[name] = fields
    missing = sorted(set(FIXTURES) - set(by_fixture))
    if missing:
        raise ValueError(f"missing fixtures: {', '.join(missing)}")
    results = []
    for name in sorted(FIXTURES):
        fields = by_fixture[name]
        filled = sum(1 for field in SCORED_FIELDS if present(fields.get(field)))
        results.append((name, filled, 100.0 * filled / _FIELDS_N))
    return results


def render(payload: object) -> str:
    results = score(payload)
    lines = [f"{'fixture':28s} {'fields':>7s}  coverage"]
    for name, filled, coverage in results:
        lines.append(f"{name:28s} {filled:2d}/{_FIELDS_N}  {coverage:6.2f}")
    regression = [
        coverage for name, _, coverage in results if name in REGRESSION_FIXTURES
    ]
    richer = [
        coverage for name, _, coverage in results if name in RICHER_FIXTURES
    ]
    mean = sum(coverage for _, _, coverage in results) / len(results)
    lines.append(
        f"fixtures={len(results)} fields={_FIELDS_N} mean={mean:.2f} "
        f"regression={sum(regression) / len(regression):.2f} "
        f"richer={sum(richer) / len(richer):.2f}"
    )
    return "\n".join(lines) + "\n"


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: python -m bench.score <result.json>")
        return 2
    try:
        payload = json.loads(Path(argv[1]).read_text())
        print(render(payload), end="")
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(f"SCORE FAIL: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
