"""Every third-party import in crawl/ must be declared in pyproject.

Seeded by the ddgs incident (2026-12-02): a lane installed ddgs ad-hoc into
the local venv, every local test passed, and CI's frozen sync never saw the
module - its tests skipped, the new code went uncovered, and the coverage
floor failed the push. This gate fails at the import check, before coverage
can.
"""
import ast
import sys
import tomllib
from importlib.metadata import packages_distributions
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

# Module names that belong to the package itself, not to a dependency.
LOCAL = {"crawl"}

# Module name -> distribution name where they differ. packages_distributions
# resolves these on a synced machine; the alias keeps the check working when
# the module is uninstalled (the CI state that let the ddgs incident through).
_ALIASES = {"usp": "ultimate-sitemap-parser", "lolhtml": "python-lolhtml"}


def _declared_distributions() -> set[str]:
    data = tomllib.loads((REPO / "pyproject.toml").read_text())
    project = data["project"]
    declared: set[str] = set()
    for spec in list(project.get("dependencies", [])):
        declared.add(_name(spec))
    for extra in project.get("optional-dependencies", {}).values():
        for spec in extra:
            declared.add(_name(spec))
    return {name.lower() for name in declared}


def _name(requirement: str) -> str:
    """Distribution name from a requirement line like 'ddgs>=9.16.1'."""
    buf = []
    for char in requirement:
        if char in ">=<!~;[":
            break
        buf.append(char)
    return "".join(buf).strip().lower()


def undeclared_third_party(
    declared: set[str] | None = None,
    module_to_dist: dict[str, list[str]] | None = None,
) -> dict[str, str]:
    """Map module -> file for third-party imports missing from pyproject.

    A module is declared when its distribution (or its alias) is in the
    declared set. A module with no distribution mapping is declared only if
    its own name matches - that is the uninstalled-on-CI state, and when the
    name is also missing from pyproject it is exactly the ddgs failure class.
    """
    if declared is None:
        declared = _declared_distributions()
    if module_to_dist is None:
        module_to_dist = packages_distributions()
    found: dict[str, str] = {}
    for path in sorted((REPO / "crawl").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name.split(".")[0] for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module.split(".")[0]]
            for name in names:
                if name in LOCAL or name in found:
                    continue
                # compression is the 3.14 stdlib zstd module: absent from
                # sys.stdlib_module_names on 3.12/3.13, where cache.py uses
                # the declared zstandard backend behind a guard instead.
                if name in sys.stdlib_module_names or name == "compression":
                    continue
                dists = [
                    dist.lower() for dist in module_to_dist.get(name, [])
                ]
                if any(dist in declared for dist in dists):
                    continue
                alias = _ALIASES.get(name, name)
                if name in declared or alias in declared:
                    continue
                found[name] = str(path.relative_to(REPO))
    return found


def test_every_third_party_import_is_declared():
    undeclared = undeclared_third_party()
    assert not undeclared, (
        "imports missing from pyproject (the ddgs failure class: an ad-hoc "
        f"local install passes locally and breaks CI's frozen sync): {undeclared}"
    )


def test_gate_bites():
    """Seeded failure: hide a real dependency and the check must flag it."""
    real = undeclared_third_party()
    assert real == {}
    # Simulate the ddgs incident exactly: the module is imported, uninstalled
    # (no dist mapping), and absent from pyproject's declared set.
    import unittest.mock

    declared = _declared_distributions() - {"trafilatura"}
    hidden = {
        k: v
        for k, v in packages_distributions().items()
        if "trafilatura" not in [d.lower() for d in v]
    }
    with unittest.mock.patch(
        "importlib.metadata.packages_distributions", return_value=hidden
    ):
        flagged = undeclared_third_party(declared=declared, module_to_dist=hidden)
    assert any(module.startswith("trafilatura") for module in flagged), (
        f"gate did not detect a hidden dependency: {flagged}"
    )
