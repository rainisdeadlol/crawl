"""Tests for verify/done.py is_done contract.

Copyright 2026 Example Signals, Inc.
"""

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from verify.done import is_done


class TestIsDone(unittest.TestCase):
    def setUp(self) -> None:
        self.dirs: list[Path] = []
        super().setUp()

    def tearDown(self) -> None:
        for d in self.dirs:
            shutil.rmtree(d, ignore_errors=True)
        self.dirs.clear()
        super().tearDown()

    def _run_dir(self, *, target="3", resume="run-1 /tmp/ptr",
                 exit_code="0", rows=(("r1",), ("r2",), ("r3",))) -> Path:
        d = Path(tempfile.mkdtemp())
        self.dirs.append(d)
        (d / "TARGET").write_text(str(target))
        (d / "RESUME").write_text(resume)
        (d / "EXIT").write_text(f"run-1 {exit_code}")
        (d / "results.jsonl").write_text(
            "".join(json.dumps({"request_id": rid,
                                "run_id": "run-1",
                                "fields": {"title": "ok"}}) + "\n"
                  for rid, in rows)
        )
        return d

    def test_full_run_is_done(self):
        d = self._run_dir()
        self.assertTrue(is_done(d))

    def test_shortfalls_are_not_done(self):
        cases = {
            "target-not-digit": dict(target="abc"),
            "target-less-one": dict(target="0"),
            "missing-resume": dict(resume=""),
            "resume-one-part": dict(resume="run-1"),
            "exit-run-id-mismatch": dict(exit_code="run-2 0"),
            "exit-nonzero": dict(exit_code="1"),
            "request-id-dup": dict(rows=(("r1",), ("r1",), ("r3",))),
        }
        for name, kwargs in cases.items():
            with self.subTest(name=name):
                d = self._run_dir(**kwargs)
                self.assertFalse(is_done(d))


if __name__ == "__main__":
    unittest.main()
