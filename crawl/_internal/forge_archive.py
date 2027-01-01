"""One-request forge archive reader for git-hosted repo content URLs.

``CRAWL_FORGE_ARCHIVE`` is both the switch and the per-host archive request
budget: it defaults to ``1`` (one archive GET per forge host per instance);
``0`` explicitly keeps every URL on the origin path.
"""
from __future__ import annotations

import hashlib
import tarfile
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

from crawl import appconfig, config
from crawl._internal import plain_http
from crawl.schema import ExtractRecord, PortError

__all__ = [
    "ArchiveDocument",
    "ForgeArchiveSource",
    "ForgeRepo",
    "archive_url",
    "budget",
    "parse",
    "render",
]

_FLAG = "CRAWL_FORGE_ARCHIVE"
_DEFAULT_TEXT_CAP = 250_000
_USER_AGENT = "crawl/0.1 forge-archive"
# Default-on wire cap: Content-Length is pre-checked and streamed bytes are
# enforced, so a missing or lying header cannot sneak a repo payload past it.
_MAX_ARCHIVE_BYTES = 8 * 1024 * 1024
_FORGE_HOSTS = frozenset(
    {
        "github.com",
        "www.github.com",
        "gitlab.com",
        "www.gitlab.com",
        "codeberg.org",
        "www.codeberg.org",
    }
)
# Host-owned top-level paths that are not user/org names, on any of the three
# forges. A real owner with one of these names would be a false negative and
# fall back to the origin path, never a false positive.
_NON_REPO_ROOTS = frozenset(
    {
        "about",
        "account",
        "admin",
        "api",
        "apps",
        "assets",
        "attachments",
        "avatar",
        "collections",
        "contact",
        "copilot",
        "customer-stories",
        "dashboard",
        "education",
        "enterprise",
        "enterprises",
        "events",
        "explore",
        "features",
        "follow",
        "followers",
        "following",
        "gist",
        "gists",
        "groups",
        "help",
        "join",
        "login",
        "logout",
        "marketplace",
        "network",
        "news",
        "nonprofit",
        "notifications",
        "oauth",
        "org",
        "orgs",
        "organizations",
        "profiles",
        "pricing",
        "projects",
        "pull",
        "pulls",
        "repos",
        "search",
        "security",
        "session",
        "sessions",
        "settings",
        "signin",
        "signout",
        "site",
        "snippets",
        "sponsor",
        "sponsors",
        "sponsorships",
        "stars",
        "student",
        "students",
        "team",
        "teams",
        "topics",
        "trending",
        "tutorials",
        "uploads",
        "user",
        "users",
        "watch",
        "watching",
    }
)
_GITEA_REF_KINDS = frozenset({"branch", "tag", "commit"})
_LIMIT_HEADERS = (
    "x-ratelimit-limit",
    "x-ratelimit-remaining",
    "ratelimit",
    "ratelimit-policy",
    "retry-after",
)


@dataclass(frozen=True, slots=True)
class ForgeRepo:
    forge: str
    owner: str
    name: str
    ref: str = "HEAD"


@dataclass(frozen=True, slots=True)
class ArchiveDocument:
    path: str
    body: bytes
    size: int
    mode: int
    mtime: float
    forge: str
    repo: str
    ref: str
    archive_sha: str = ""


def budget() -> int:
    """Archive-request budget per forge host; defaults to 1, 0 turns it off."""
    raw = appconfig.value(_FLAG, 1)
    try:
        value = int(str(raw))
    except (ValueError, TypeError):
        return 0
    return value if value > 0 else 0


def parse(url: str) -> ForgeRepo | None:
    """Repo content URL on GitHub/GitLab/Codeberg; None for every other URL."""
    try:
        split = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if split.scheme not in {"http", "https"}:
        return None
    # The lane builds a bare archive URL, so embedded credentials would be
    # silently dropped; hand the URL to the origin path instead.
    if split.username is not None or split.password is not None:
        return None
    host = (split.hostname or "").lower().rstrip(".")
    if host not in _FORGE_HOSTS:
        return None
    if host in {"github.com", "www.github.com"}:
        forge = "github"
    elif host in {"gitlab.com", "www.gitlab.com"}:
        forge = "gitlab"
    else:
        forge = "codeberg"
    segments = [urllib.parse.unquote(part) for part in split.path.split("/") if part]
    if not segments or segments[0] in _NON_REPO_ROOTS:
        return None
    if forge == "gitlab":
        # gitlab.com/<namespace>/<repo>/-/tree/<ref>/<path>: the "-" marker
        # splits the project path from the ref.
        view_index: int | None = None
        ref = "HEAD"
        for index in range(len(segments) - 2):
            if segments[index] == "-" and segments[index + 1] == "tree":
                view_index = index
                ref = segments[index + 2]
                break
        if view_index is not None:
            if segments[view_index + 1] != "tree":
                # /-/blob/ and /-/raw/ name one file; the archive would
                # answer a one-file question with the whole tree.
                return None
            segments = segments[:view_index]
        elif "-" in segments:
            # The marker names a subpage (issues, merges, ...), not a view.
            return None
        if len(segments) < 2:
            return None
        return ForgeRepo(forge, "/".join(segments[:-1]), segments[-1], ref)
    if len(segments) < 2:
        return None
    owner, name = segments[0], segments[1]
    if len(segments) == 2:
        return ForgeRepo(forge, owner, name, "HEAD")
    if forge == "codeberg":
        # Gitea: /src/<branch|tag|commit>/<ref> routes only when nothing
        # follows the ref: with a path after it the URL can be a single
        # file, and /raw/ is always a file. Origin path for those.
        if (
            len(segments) == 5
            and segments[2] == "src"
            and segments[3] in _GITEA_REF_KINDS
        ):
            return ForgeRepo(forge, owner, name, segments[4])
        return None
    if len(segments) >= 4 and segments[2] == "tree":
        return ForgeRepo(forge, owner, name, segments[3])
    # Exactly three segments is every other repo subpage (issues, commits,
    # releases, ...), none of which is a content tree.
    return None


def archive_url(repo: ForgeRepo) -> str:
    """The single GET that returns the whole repo at ``repo.ref``."""
    owner = urllib.parse.quote(repo.owner, safe="")
    name = urllib.parse.quote(repo.name, safe="")
    if repo.forge == "github":
        # codeload takes the ref as a path remainder, so slashes in a branch
        # name survive; the other two forges take one encoded segment.
        return f"https://codeload.github.com/{owner}/{name}/tar.gz/{urllib.parse.quote(repo.ref, safe='/')}"
    if repo.forge == "gitlab":
        project = urllib.parse.quote(f"{repo.owner}/{repo.name}", safe="")
        ref = urllib.parse.quote(repo.ref, safe="")
        return (
            f"https://gitlab.com/api/v4/projects/{project}"
            f"/repository/archive.tar.gz?sha={ref}"
        )
    return f"https://codeberg.org/{owner}/{name}/archive/{urllib.parse.quote(repo.ref, safe='')}.tar.gz"


def render(
    docs: list[ArchiveDocument], url: str, *, max_chars: int = _DEFAULT_TEXT_CAP
) -> ExtractRecord:
    """Compose per-file documents into one record with the labels that ship."""
    if not docs:
        raise PortError(f"forge archive: no documents for {url}")
    first = docs[0]
    text = _compose(docs, max_chars)
    return ExtractRecord(
        title=first.repo,
        text=text,
        # The same sections are valid markdown as plain text; no fence
        # language guessing needed for an inventory of source files.
        markdown=text,
        fields={
            "forge": first.forge,
            "repo": first.repo,
            "ref": first.ref,
            "archive_sha": first.archive_sha,
            "files": [{"path": doc.path, "bytes": doc.size} for doc in docs],
        },
    )


def _compose(docs: list[ArchiveDocument], cap: int) -> str:
    """Join file sections, stopping at the ship cap so huge repos stay cheap."""
    out: list[str] = []
    used = 0
    for doc in docs:
        section = ("" if not out else "\n\n") + f"## {doc.path}\n\n" + doc.body.decode(
            "utf-8", "replace"
        )
        if cap > 0 and used + len(section) > cap:
            # Ship the prefix that fits: a large file at the tail of the
            # archive must not erase the whole remaining budget.
            out.append(section[: cap - used])
            break
        out.append(section)
        used += len(section)
    return "".join(out)


class ForgeArchiveSource:
    """Reads a repo tarball in one request and labels every file document.

    The budget counts archive GETs per archive host on this instance, so no
    retry loop can out-request the flag's value.
    """

    def __init__(
        self,
        *,
        budget: int = 1,
        max_bytes: int = _MAX_ARCHIVE_BYTES,
        max_unpacked: int = config.MAX_DECOMPRESSED_BYTES,
        opener: Callable[..., Any] | None = None,
    ) -> None:
        self._budget = budget if budget > 0 else 0
        self._max_bytes = max_bytes
        self._max_unpacked = max_unpacked
        self._opener = opener or urllib.request.urlopen
        self._used: dict[str, int] = {}

    def fetch(self, url: str, *, timeout: float = 20.0) -> list[ArchiveDocument]:
        """One archive GET; PortError on any failure or budget exhaustion."""
        repo = parse(url)
        if repo is None:
            raise PortError(
                f"forge archive: {url} is not a repo content URL on a supported forge"
            )
        target = archive_url(repo)
        host = (urllib.parse.urlsplit(target).hostname or "").lower()
        used = self._used.get(host, 0)
        if used >= self._budget:
            raise PortError(
                f"forge archive budget exhausted for {host}: {self._budget} request(s)"
            )
        self._used[host] = used + 1
        plain_http.check_url(target)
        request = urllib.request.Request(
            target, headers={"User-Agent": _USER_AGENT, "Accept": "application/gzip"}
        )
        try:
            return self._read(request, repo, timeout)
        except PortError:
            raise
        except urllib.error.HTTPError as exc:
            raise PortError(_observed_limit(host, exc)) from exc
        except (urllib.error.URLError, OSError, tarfile.TarError, EOFError) as exc:
            raise PortError(f"forge archive {host}: {exc}") from exc

    def _read(
        self, request: urllib.request.Request, repo: ForgeRepo, timeout: float
    ) -> list[ArchiveDocument]:
        with self._opener(request, timeout=timeout) as response:
            declared = _content_length(response)
            if declared is not None and declared > self._max_bytes:
                raise PortError(
                    f"forge archive {repo.forge}: Content-Length "
                    f"{declared:,} exceeds the {self._max_bytes:,} byte cap"
                )
            reader = _HashedReader(response, self._max_bytes)
            # r|gz is streaming: only read/readinto/close are used, which the
            # reader implements; the tarfile protocol also names writers.
            with tarfile.open(fileobj=reader, mode="r|gz") as tar:  # pyright: ignore[reportCallIssue, reportArgumentType]
                docs = _files(tar, repo, self._max_unpacked)
            reader.drain()
        if not docs:
            raise PortError(f"forge archive: no files in {request.full_url}")
        sha = reader.hexdigest()
        return [replace(doc, archive_sha=sha) for doc in docs]


def _content_length(response: Any) -> int | None:
    """Declared body size, or None when missing or unparseable."""
    headers = getattr(response, "headers", None)
    value = headers.get("Content-Length") if headers is not None else None
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class _HashedReader:
    """Hashes every wire byte and enforces the archive response byte cap.

    tar closes the fileobj it was handed, so close() must leave the response
    alone: the lane drains it afterwards to hash the whole body.
    """

    def __init__(self, raw: Any, max_bytes: int) -> None:
        self._raw = raw
        self._max = max_bytes
        self._seen = 0
        self._sha = hashlib.sha256()

    def read(self, size: int = -1) -> bytes:
        data = self._raw.read(size)
        self._seen += len(data)
        if self._seen > self._max:
            raise PortError(
                f"forge archive: response exceeds the {self._max:,} byte cap"
            )
        self._sha.update(data)
        return data

    def readinto(self, buffer: Any) -> int:
        data = self.read(len(buffer))
        buffer[: len(data)] = data
        return len(data)

    def drain(self) -> None:
        while self.read(1 << 20):
            pass

    def hexdigest(self) -> str:
        return self._sha.hexdigest()

    def close(self) -> None:
        # The HTTP response outlives this reader; _read() closes it.
        pass


def _files(
    tar: tarfile.TarFile, repo: ForgeRepo, max_unpacked: int
) -> list[ArchiveDocument]:
    docs: list[ArchiveDocument] = []
    unpacked = 0
    label_repo = f"{repo.owner}/{repo.name}"
    for member in tar:
        if not member.isfile():
            continue
        # Forged archives are rooted at <repo>-<ref>/; nothing is written to
        # disk, so a stray traversal name is only skipped, never extracted.
        if "/" not in member.name:
            continue
        path = member.name.split("/", 1)[1]
        if not path or path.startswith("/") or ".." in path.split("/"):
            continue
        handle = tar.extractfile(member)
        if handle is None:
            continue
        unpacked += member.size
        if unpacked > max_unpacked:
            raise PortError(
                f"forge archive: unpacked files exceed the {max_unpacked:,} byte budget"
            )
        docs.append(
            ArchiveDocument(
                path=path,
                body=handle.read(),
                size=member.size,
                mode=member.mode,
                mtime=member.mtime,
                forge=repo.forge,
                repo=label_repo,
                ref=repo.ref,
            )
        )
    return docs


def _observed_limit(host: str, exc: urllib.error.HTTPError) -> str:
    headers = getattr(exc, "headers", None) or getattr(exc, "hdrs", None)
    observed: list[str] = []
    if headers is not None:
        for key in _LIMIT_HEADERS:
            value = headers.get(key)
            if value:
                observed.append(f"{key}={value}")
    detail = f" [{', '.join(observed)}]" if observed else ""
    return f"forge archive {host}: HTTP {exc.code}{detail}"
