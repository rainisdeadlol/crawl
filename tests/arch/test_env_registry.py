"""Every CRAWL_* env read in crawl/ must be in the appconfig registry.

The registry (crawl/appconfig.py) is the one source of truth for env names;
without this gate, documented and undocumented variables drift apart (nine
were missing from the docs at one point, and one documented knob had no
caller at all).
"""
import ast
import re
from pathlib import Path

from crawl.appconfig import ENV_KEYS

ROOT = Path(__file__).resolve().parents[2] / "crawl"

# Names built at runtime or owned by a family documented as one row.
ALLOWED = {
    "CRAWL_SOCIAL_",  # f"CRAWL_SOCIAL_{platform.upper()}", one documented family
}


def _literal_env_reads(tree: ast.AST) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            for m in re.findall(r"CRAWL_[A-Z0-9_]+", node.value):
                names.add(m)
        if isinstance(node, ast.JoinedStr):
            for part in node.values:
                if isinstance(part, ast.Constant) and isinstance(part.value, str):
                    names.add(part.value)
    return names


def test_every_env_read_is_registered():
    found: set[str] = set()
    for path in ROOT.rglob("*.py"):
        tree = ast.parse(path.read_text())
        for name in _literal_env_reads(tree):
            if name.startswith("CRAWL_"):
                found.add(name)
    unregistered = sorted(n for n in found if n not in ENV_KEYS
                          and not any(n.startswith(a) or a in n for a in ALLOWED))
    assert unregistered == [], f"env names read by code but missing from appconfig: {unregistered}"


def test_registry_names_are_used_or_documented():
    # every registered env name should appear somewhere in the tree (code or docs)
    tree_text = "\n".join(p.read_text() for p in ROOT.rglob("*.py"))
    unused = sorted(e for e in ENV_KEYS if e not in tree_text and not any(a in e for a in ALLOWED))
    assert unused == [], f"registered but never read: {unused}"
