import ast
from pathlib import Path

import crawl

STATE_NAMES = {
    "_router_prewarmed", "_FAN_AIMD", "_CAPS_CACHE", "CAPS", "HostBudget",
    "_SHARED_FETCH_STATE", "_RECORDS_CACHE", "_PRODUCTION_CACHE", "_warm_parsers",
}
REGISTRY_ALLOWLIST = {"events"}
MUTABLE = (ast.Dict, ast.List, ast.Set, ast.DictComp, ast.ListComp, ast.SetComp)


def violations(path: Path) -> set[str]:
    tree = ast.parse(path.read_text())
    bad: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign) and node.target is not None:
            targets = [node.target]
        else:
            continue
        for target in targets:
            if not isinstance(target, ast.Name):
                continue
            name = target.id
            if name.startswith("__"):
                continue
            if name in STATE_NAMES:
                bad.add(name)
            if path.stem not in REGISTRY_ALLOWLIST and isinstance(node.value, MUTABLE):
                bad.add(name)
    return bad


def test_no_module_level_state_in_runtime():
    root = Path(crawl.__file__).parent
    for path in root.rglob("*.py"):
        found = violations(path)
        assert found == set(), f"{path} leaks module state: {found}"


def test_scanner_detects_seeded_state_name(tmp_path):
    leak = tmp_path / "leak.py"
    leak.write_text("_SHARED_FETCH_STATE = {}\n")
    assert "_SHARED_FETCH_STATE" in violations(leak)


def test_scanner_detects_seeded_mutable_container(tmp_path):
    leak = tmp_path / "leak.py"
    leak.write_text("cache = {}\n")
    assert "cache" in violations(leak)
