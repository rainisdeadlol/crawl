import ast
from pathlib import Path

import crawl
import crawl.api as api


def test_run_called_exactly_once(local_page, make_request, monkeypatch):
    calls = {"n": 0}
    original = api.run

    async def spy(request, ctx, scope, **kwargs):
        calls["n"] += 1
        return await original(request, ctx, scope, **kwargs)

    monkeypatch.setattr(api, "run", spy)
    import asyncio
    asyncio.run(api.crawl(make_request(local_page)))
    assert calls["n"] == 1


def test_crawlresult_built_only_in_schema_and_pipeline():
    root = Path(crawl.__file__).parent
    allowed = {"schema.py", "pipeline.py"}
    for path in root.rglob("*.py"):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "CrawlResult"
            ):
                assert path.name in allowed, f"{path} constructs CrawlResult"
