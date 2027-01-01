"""Public-path tests must exist for each ported capability.

Guards the port rule: a capability ported as a helper with only
helper-level tests is not done. A test counts only when it drives
crawl()/crawl_many()/crawl_frontier(), the public API in crawl.api.
"""
from __future__ import annotations

import ast
from pathlib import Path

INTEGRATION = Path(__file__).resolve().parents[1] / "integration"
PUBLIC_PATHS = frozenset({"crawl", "crawl_many", "crawl_frontier"})


def _goes_through_public_path(path: Path) -> bool:
    """True if the test file calls (or imports from crawl.api) a public entry."""
    tree = ast.parse(path.read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module in {"crawl", "crawl.api"}:
            if {alias.name for alias in node.names} & PUBLIC_PATHS:
                return True
        if isinstance(node, ast.Call):
            func = node.func
            name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None
            if name in PUBLIC_PATHS:
                return True
    return False


def test_ported_capabilities_have_public_path_tests():
    required = {
        "links": "test_extraction_surface.py",
        "images": "test_extraction_surface.py",
        "iframes": "test_extraction_surface.py",
        "citations": "test_extraction_surface.py",
        "robots": "test_robots.py",
        "docx": "test_document_routes.py",
        "source maps": "test_source_map_wiring.py",
        "pacing": "test_cross_request_pacing.py",
        "transport retry": "test_transport_retry.py",
    }
    missing = []
    for name, file in required.items():
        path = INTEGRATION / file
        if not path.exists():
            missing.append(f"{name} ({file} is missing)")
        elif not _goes_through_public_path(path):
            missing.append(f"{name} ({file} has no crawl/crawl_many/crawl_frontier use)")
    assert not missing, f"capability without a public-path test: {', '.join(missing)}"
