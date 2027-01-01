"""ForgeArchiveSource: one archive GET per repo URL. Offline, fixture only."""
from __future__ import annotations

import io
import tarfile
import urllib.error
from email.message import Message
from pathlib import Path

import pytest

from crawl._internal import forge_archive
from crawl.schema import PortError

FIXTURE = (
    Path(__file__).resolve().parents[2]
    / "crawl" / "fixtures" / "forge_archive" / "codeload-markupsafe-head.tar.gz"
)
REPO_URL = "https://github.com/pallets/markupsafe"
ARCHIVE_SHA = "6e8fedc4875455e2ddfa33157280630dd26ebf5a1da1f49b1df930ec91b8e779"


def _fixture_opener(request, timeout=None):
    return FIXTURE.open("rb")


def _source(**kw):
    return forge_archive.ForgeArchiveSource(budget=1, opener=_fixture_opener, **kw)


# --- flag ------------------------------------------------------------------


def test_flag_defaults_to_one_request_per_host(monkeypatch):
    monkeypatch.delenv("CRAWL_FORGE_ARCHIVE", raising=False)
    assert forge_archive.budget() == 1


def test_flag_zero_is_the_explicit_kill_switch(monkeypatch):
    monkeypatch.setenv("CRAWL_FORGE_ARCHIVE", "0")
    assert forge_archive.budget() == 0


@pytest.mark.parametrize(
    ("value", "expected"),
    [("0", 0), ("1", 1), ("3", 3), ("bogus", 0), ("-2", 0)],
)
def test_flag_values_are_request_budgets(monkeypatch, value, expected):
    monkeypatch.setenv("CRAWL_FORGE_ARCHIVE", value)
    assert forge_archive.budget() == expected


# --- url gate --------------------------------------------------------------


def test_parse_github_views():
    assert forge_archive.parse(REPO_URL) == forge_archive.ForgeRepo(
        "github", "pallets", "markupsafe", "HEAD"
    )
    assert forge_archive.parse("https://www.github.com/pallets/markupsafe/") == (
        forge_archive.ForgeRepo("github", "pallets", "markupsafe", "HEAD")
    )
    # tree URLs are directories: the archive gives the repo they live in.
    assert forge_archive.parse(
        "https://github.com/pallets/markupsafe/tree/main/src"
    ) == forge_archive.ForgeRepo("github", "pallets", "markupsafe", "main")
    assert forge_archive.parse(
        "https://github.com/pallets/markupsafe/tree/main"
    ) == forge_archive.ForgeRepo("github", "pallets", "markupsafe", "main")


def test_parse_github_single_file_urls_stay_on_the_origin_path():
    # A blob/raw URL names one file; the archive would answer a one-file
    # question with the whole tree, so the lane never routes them.
    assert forge_archive.parse(
        "https://github.com/pallets/markupsafe/blob/main/README.md"
    ) is None
    assert forge_archive.parse(
        "https://github.com/pallets/markupsafe/raw/v1/x.py?raw=1"
    ) is None


def test_parse_gitlab_nested_namespace():
    assert forge_archive.parse("https://gitlab.com/gitlab-org/cli") == (
        forge_archive.ForgeRepo("gitlab", "gitlab-org", "cli", "HEAD")
    )
    assert forge_archive.parse("https://gitlab.com/a/b/c/-/tree/main/src") == (
        forge_archive.ForgeRepo("gitlab", "a/b", "c", "main")
    )
    assert forge_archive.parse("https://gitlab.com/a/b/-/raw/v1/f.py") is None
    assert forge_archive.parse("https://gitlab.com/a/b/-/blob/main/f.py") is None


def test_parse_codeberg_src_view():
    assert forge_archive.parse("https://codeberg.org/forgejo/forgejo") == (
        forge_archive.ForgeRepo("codeberg", "forgejo", "forgejo", "HEAD")
    )
    # Bare /src/<kind>/<ref> is a directory listing: routes. Anything after
    # the ref can be a file, and /raw/ is always a file: origin path.
    assert forge_archive.parse(
        "https://codeberg.org/o/r/src/branch/main"
    ) == forge_archive.ForgeRepo("codeberg", "o", "r", "main")
    assert forge_archive.parse(
        "https://codeberg.org/o/r/src/tag/v1.0"
    ) == forge_archive.ForgeRepo("codeberg", "o", "r", "v1.0")
    assert forge_archive.parse(
        "https://codeberg.org/o/r/src/branch/feature-x/docs/x.md"
    ) is None
    assert forge_archive.parse(
        "https://codeberg.org/o/r/raw/tag/v1.0/README.md"
    ) is None
    assert forge_archive.parse(
        "https://codeberg.org/o/r/src/commit/abc123/f.py"
    ) is None


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/o/r",
        "https://api.github.com/repos/o/r",
        "https://gist.github.com/o/abc",
        "https://raw.githubusercontent.com/o/r/main/f.py",
        "https://codeload.github.com/o/r/tar.gz/main",
        "https://github.com/settings/profile",
        "https://github.com/topics/python",
        "https://github.com/features",
        "https://github.com/o/r/issues",
        "https://github.com/o/r/commits/main",
        "https://gitlab.com/a/b/-/issues/3",
        "https://gitlab.com/api/v4/projects/x",
        "https://gitlab.com/explore/projects",
        "https://gitlab.com/oauth/authorize",
        "https://codeberg.org/api/v1/repos/o/r",
        "https://codeberg.org/user/login",
        "github.com/o/r",
        "https://github.com/o",
        "ftp://github.com/o/r",
        "https://evil-github.com/o/r",
        "https://***@github.com/o/r",
    ],
)
def test_parse_rejects_non_repo_content(url):
    assert forge_archive.parse(url) is None


# --- archive url -----------------------------------------------------------


def test_archive_url_is_one_get_per_forge():
    repo = forge_archive.ForgeRepo
    assert forge_archive.archive_url(repo("github", "pallets", "markupsafe", "HEAD")) == (
        "https://codeload.github.com/pallets/markupsafe/tar.gz/HEAD"
    )
    assert forge_archive.archive_url(repo("github", "o", "r", "feature/x")) == (
        "https://codeload.github.com/o/r/tar.gz/feature/x"
    )
    assert forge_archive.archive_url(repo("gitlab", "a/b", "c", "main")) == (
        "https://gitlab.com/api/v4/projects/a%2Fb%2Fc/repository/archive.tar.gz?sha=main"
    )
    assert forge_archive.archive_url(repo("codeberg", "o", "r", "v1")) == (
        "https://codeberg.org/o/r/archive/v1.tar.gz"
    )


# --- fetch -----------------------------------------------------------------


def test_fetch_is_one_request_and_complete():
    seen = []

    def opener(request, timeout=None):
        seen.append((request.full_url, timeout))
        return FIXTURE.open("rb")

    docs = forge_archive.ForgeArchiveSource(budget=1, opener=opener).fetch(
        REPO_URL, timeout=5.0
    )

    assert seen == [("https://codeload.github.com/pallets/markupsafe/tar.gz/HEAD", 5.0)]
    assert len(docs) == 47
    assert docs[0].path == ".devcontainer/devcontainer.json"
    assert len(docs[0].body) == docs[0].size
    assert docs[0].forge == "github"
    assert docs[0].repo == "pallets/markupsafe"
    assert docs[0].ref == "HEAD"
    assert docs[0].archive_sha == ARCHIVE_SHA
    assert all(d.archive_sha == ARCHIVE_SHA for d in docs)
    # archive root stripped, directories never become documents
    assert all(not d.path.startswith("markupsafe") for d in docs)
    assert not any(d.path == ".github" for d in docs)


def test_fetch_rejects_a_url_that_is_not_a_repo():
    src = forge_archive.ForgeArchiveSource(budget=1, opener=_fixture_opener)
    with pytest.raises(PortError, match="not a repo"):
        src.fetch("https://example.com/x")


def test_fetch_budget_is_per_host_and_blocks_a_second_loop():
    src = _source()
    assert len(src.fetch(REPO_URL)) == 47
    with pytest.raises(PortError, match="budget"):
        src.fetch(REPO_URL)


def test_fetch_budget_does_not_block_a_second_host():
    src = _source()
    src.fetch(REPO_URL)
    assert len(src.fetch("https://codeberg.org/o/r")) == 47


def test_fetch_byte_cap_refuses_an_over_large_archive():
    src = _source(max_bytes=1024)
    with pytest.raises(PortError, match="byte cap"):
        src.fetch(REPO_URL)


def test_fetch_unpacked_budget_refuses_a_greedy_repo():
    src = _source(max_unpacked=1)
    with pytest.raises(PortError, match="byte budget"):
        src.fetch(REPO_URL)


def test_fetch_empty_archive_is_an_error():
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        root = tarfile.TarInfo("repo-HEAD")
        root.type = tarfile.DIRTYPE
        tf.addfile(root)

    def opener(request, timeout=None):
        return io.BytesIO(buf.getvalue())

    src = forge_archive.ForgeArchiveSource(budget=1, opener=opener)
    with pytest.raises(PortError, match="no files"):
        src.fetch(REPO_URL)


def test_fetch_non_tar_body_is_a_port_error():
    def opener(request, timeout=None):
        return io.BytesIO(b"<html>login wall</html>")

    src = forge_archive.ForgeArchiveSource(budget=1, opener=opener)
    with pytest.raises(PortError):
        src.fetch(REPO_URL)


def test_fetch_reports_the_limit_observed_on_a_refusal():
    headers = Message()
    headers["x-ratelimit-remaining"] = "0"
    headers["retry-after"] = "30"

    def opener(request, timeout=None):
        raise urllib.error.HTTPError(
            request.full_url, 403, "Forbidden", headers, None
        )

    src = forge_archive.ForgeArchiveSource(budget=1, opener=opener)
    with pytest.raises(PortError) as excinfo:
        src.fetch(REPO_URL)
    message = str(excinfo.value)
    assert "403" in message
    assert "x-ratelimit-remaining=0" in message


# --- size caps ---------------------------------------------------------------


class _FakeResponse(io.BytesIO):
    """BytesIO with response headers; the shape urllib gives _read()."""

    def __init__(self, body: bytes, headers: Message | None = None) -> None:
        super().__init__(body)
        self.headers = headers or Message()

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


class _NoReadBody(_FakeResponse):
    """Refuses to serve a body: a Content-Length refusal must not read one."""

    def read(self, *args: object) -> bytes:
        raise AssertionError("body must not be read after a Content-Length refusal")

    def readinto(self, buffer: object) -> int:
        raise AssertionError("body must not be read after a Content-Length refusal")


def test_content_length_over_the_cap_is_refused_before_reading():
    headers = Message()
    headers["Content-Length"] = str(9 * 1024 * 1024)

    def opener(request, timeout=None):
        return _NoReadBody(b"irrelevant", headers)

    src = forge_archive.ForgeArchiveSource(budget=1, opener=opener)
    with pytest.raises(PortError, match="Content-Length"):
        src.fetch(REPO_URL)


def test_missing_content_length_streams_and_succeeds():
    def opener(request, timeout=None):
        return _FakeResponse(FIXTURE.read_bytes())

    docs = forge_archive.ForgeArchiveSource(budget=1, opener=opener).fetch(REPO_URL)
    assert len(docs) == 47


def test_incorrect_content_length_cannot_sneak_an_oversize_stream_past():
    import io as _io
    import os as _os
    import tarfile as _tarfile

    # A VALID tar.gz whose wire size exceeds the cap, behind a header that
    # claims 10 bytes: the streamed cap must catch what the header hid.
    raw = _os.urandom(9 * 1024 * 1024)
    buf = _io.BytesIO()
    with _tarfile.open(fileobj=buf, mode="w:gz", compresslevel=1) as tf:
        info = _tarfile.TarInfo("repo-HEAD/big.bin")
        info.size = len(raw)
        tf.addfile(info, _io.BytesIO(raw))
    body = buf.getvalue()
    assert len(body) > 8 * 1024 * 1024
    headers = Message()
    headers["Content-Length"] = "10"

    def opener(request, timeout=None):
        return _FakeResponse(body, headers)

    src = forge_archive.ForgeArchiveSource(budget=1, opener=opener)
    with pytest.raises(PortError, match="byte cap"):
        src.fetch(REPO_URL)


# --- render ----------------------------------------------------------------


def test_render_fills_the_text_budget_with_a_tail_file_prefix():
    docs = _source().fetch(REPO_URL)
    record = forge_archive.render(docs, REPO_URL, max_chars=100_000)
    # 46 small files are 83k chars; uv.lock (251k) must supply the rest as a
    # prefix, not be dropped and leave the budget half empty.
    assert len(record.text) == 100_000
    assert "## uv.lock" in record.text
    assert len(record.fields["files"]) == 47


def test_render_labels_every_document_and_composes_text():
    docs = _source().fetch(REPO_URL)
    record = forge_archive.render(docs, REPO_URL)

    assert record.title == "pallets/markupsafe"
    assert record.markdown == record.text
    assert "## .devcontainer/devcontainer.json" in record.text
    assert record.fields["forge"] == "github"
    assert record.fields["repo"] == "pallets/markupsafe"
    assert record.fields["ref"] == "HEAD"
    assert record.fields["archive_sha"] == ARCHIVE_SHA
    assert len(record.fields["files"]) == 47
    assert record.fields["files"][0] == {
        "path": ".devcontainer/devcontainer.json",
        "bytes": docs[0].size,
    }
