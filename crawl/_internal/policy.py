"""Content policy: navigation, error and interstitial filler is never success."""
from __future__ import annotations

_TEXT_FLOOR = 40
# Walls announce themselves at the head; long articles can quote a gate later.
_HEAD_CHAR_LIMIT = 600

_INTERSTITIAL_PHRASES = (
    "just a moment",
    "attention required",
    "checking your browser",
    "enable javascript and cookies",
    "verify you are human",
    "javascript is disabled",
    "please enable javascript",
    "enable javascript and then reload",
    "verify you're not a robot",
    "request could not be satisfied",
    "request has been flagged as potentially automated",
    "triggerinterstitialchallenge",
    "access denied",
    "403 error",
    "captcha",
    "about this capture",
    "you need to enable javascript",
    "making sure you're not a bot",
)


# A wall utterance with a second corroborating phrase is decisive. A single
# generic term can be an article topic, so it must not fail real content.
_GENERIC_PHRASES = frozenset({
    "captcha",
    "access denied",
    "403 error",
    "about this capture",
    # Embedded media asks for JavaScript inside a real article. It must be
    # corroborated by a second wall phrase before the page is rejected.
    "you need to enable javascript",
})


def usable_text(body: bytes, text: str) -> bool:
    """True when the extracted text is page content, not filler."""
    stripped = text.strip()
    if len(stripped) < _TEXT_FLOOR and not _has_table_rows(body):
        return False
    head = stripped[:_HEAD_CHAR_LIMIT].lower()
    hits = {phrase for phrase in _INTERSTITIAL_PHRASES if phrase in head}
    if not hits:
        return True
    if any(phrase not in _GENERIC_PHRASES for phrase in hits):
        return False
    return len(hits) < 2


def _has_table_rows(body: bytes) -> bool:
    # shortcut: marker pair instead of a DOM parse; a filler page never carries a table
    lowered = body.lower()
    return b"<table" in lowered and b"<tr" in lowered
