"""Resume proof for the cache replay checkpoint.

The index row is the resume commit marker, and callers write it last (see
``pipeline.run``: result row, then index), so a URL with a marker is always
whole: fetch row, result row, index row. Resume is by id: marker present =
committed, marker absent = redo. A checkpoint write that fails must leave no
marker, never a half-claim.
"""

import subprocess
import sys
import textwrap
import time

from crawl.adapters.cache import DiskCachePort
from crawl.schema import FetchRecord

N = 200
URL = "http://example.test/a"


def test_failed_checkpoint_write_leaves_no_commit_marker(
    tmp_path, monkeypatch, caplog
):
    port = DiskCachePort(tmp_path / "cache")

    def boom(*args, **kwargs):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(port._cache, "set", boom)
    port.index_put(URL, "a" * 64, validators={"etag": '"x"'})
    assert port.index_get(URL) is None, (
        "a failed write must not leave a marker claiming the row committed"
    )
    assert "http://example.test/a" in caplog.text, "the failed write must be logged"
    port.close()


_WRITER = textwrap.dedent(
    """
    import sys, time
    from crawl.adapters.cache import DiskCachePort
    from crawl.schema import FetchRecord

    directory, n = sys.argv[1], int(sys.argv[2])
    cache = DiskCachePort(directory)
    for i in range(n):
        url = f"http://example.test/{i}"
        cache.put(
            url,
            FetchRecord(url=url, status=200, body=b"row-" + str(i).encode()),
            validators={"etag": f'"e{i}"'},
            provenance={"i": i},
        )
        cache.put_result(f"result:{i}", status="ok", fields={"i": i}, errors=[])
        cache.index_put(url, f"{i:064x}", validators={"etag": f'"e{i}"'})
        time.sleep(0.005)
    """
)


def _store(port: DiskCachePort, i: int) -> None:
    url = f"http://example.test/{i}"
    port.put(
        url,
        FetchRecord(url=url, status=200, body=b"row-" + str(i).encode()),
        validators={"etag": f'"e{i}"'},
        provenance={"i": i},
    )
    port.put_result(f"result:{i}", status="ok", fields={"i": i}, errors=[])
    port.index_put(url, f"{i:064x}", validators={"etag": f'"e{i}"'})


def _whole(port: DiskCachePort, i: int) -> bool:
    url = f"http://example.test/{i}"
    return (
        port.get(url) is not None
        and port.index_get(url) is not None
        and port.get_result(f"result:{i}") is not None
    )


def _seen(port: DiskCachePort) -> list[int]:
    return [i for i in range(N) if port.index_get(f"http://example.test/{i}") is not None]


def test_sigkill_mid_write_resumes_with_zero_lost_committed_rows(tmp_path):
    directory = tmp_path / "cache"
    script = tmp_path / "writer.py"
    script.write_text(_WRITER)
    process = subprocess.Popen(
        [sys.executable, str(script), str(directory), str(N)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    port = DiskCachePort(directory)
    killed_at = 0
    try:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if process.poll() is not None:
                break
            count = len(_seen(port))
            if count >= 30:
                killed_at = count
                process.kill()
                process.wait(timeout=10)
                break
            time.sleep(0.02)
        assert killed_at >= 30, (
            f"writer finished before the kill (committed={killed_at}); "
            f"stderr={process.stderr.read() if process.stderr is not None else ''}"
        )

        # every committed pair is whole: seen-set row => result and fetch row
        committed = _seen(port)
        assert committed, "the kill must leave committed rows behind"
        for i in committed:
            assert _whole(port, i), f"committed row {i} lost half its pair"

        assert port._cache.check() == [], f"corrupt after kill: {port._cache.check()}"

        # resume-by-id: only rows without a seen-set row are redone
        pending = [i for i in range(N) if i not in set(committed)]
        assert pending, "a mid-run kill must leave work to resume"
        for i in pending:
            _store(port, i)

        for i in range(N):
            assert _whole(port, i), f"row {i} missing after resume"
        assert _seen(port) == list(range(N))
        assert port._cache.check() == [], f"corrupt after resume: {port._cache.check()}"
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)
        port.close()
