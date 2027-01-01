"""Regression tests: interstitial walls never pass the content-usable gate."""
from __future__ import annotations

from crawl._internal.policy import usable_text

WALL_JS = (
    "JavaScript is disabled\nIn order to continue, we need to verify that you're not a robot. "
    "This requires JavaScript. Enable JavaScript and then reload the page."
)
WALL_CF = (
    "Just a moment...\nChecking your browser before accessing example.com. "
    "Please enable JavaScript and cookies to continue. Ray ID: 8a1f2c3d"
)
WALL_SCRIPT = (
    'var i = 1795431296; var j = i + Number("2165" + "3734"); '
    "function triggerInterstitialChallenge() {var xhr = new XMLHttpRequest(); "
    "xhr.open('POST', '/_sec/verify?provider=interstitial', false);}"
)
WALL_403 = (
    "403 ERROR\nThe request could not be satisfied.\nRequest blocked.\n"
    "We can't connect to the server for this app or website at this time."
)
WALL_CAPTCHA = (
    "Due to aggressive automated scraping, programmatic access is limited. "
    "Your request has been flagged as potentially automated. Please complete the CAPTCHA."
)
REAL_ARTICLE_HEAD = (
    "Scottish mortgage trust raised fresh questions this week as Tesla shares fell. "
    "Investors asked whether the fund's long-running bet on the carmaker had changed. "
    "The manager said the position remained a small part of the portfolio. " * 8
)


def test_short_walls_are_rejected():
    assert usable_text(b"<html></html>", WALL_JS) is False
    assert usable_text(b"<html></html>", WALL_CF) is False
    assert usable_text(b"<html></html>", WALL_403) is False
    assert usable_text(b"<html></html>", WALL_CAPTCHA) is False


def test_long_interstitial_script_is_rejected():
    assert usable_text(b"<html></html>", WALL_SCRIPT * 3) is False


def test_real_article_with_wall_quote_later_passes():
    text = REAL_ARTICLE_HEAD + "\nThe site asked users to enable JavaScript in 2019, but the article continued."
    assert usable_text(b"<html></html>", text) is True


def test_empty_and_table_rows_unchanged():
    assert usable_text(b"<html></html>", "") is False
    assert usable_text(b"<table><tr><td>abc</td></tr></table>", "abc") is True


def test_article_about_captcha_passes():
    article = (
        "CAPTCHA systems are getting harder to beat. This article explains how "
        "bot checks affect real users, why they fail, and what site owners can "
        "do instead. The discussion covers accessibility and cost."
    )
    assert usable_text(b"<html></html>", article) is True


def test_article_about_access_denied_passes():
    article = (
        "Access denied: how governments block the web. The report studies "
        "network policy, court orders and the effect on ordinary readers."
    )
    assert usable_text(b"<html></html>", article) is True


def test_article_with_embedded_video_notice_passes():
    text = (
        "Joshua Wong, face of Hong Kong's pro-democracy protests, jailed for 10 years - BBC News"
        "BBC Homepage Skip to content News World Asia China Joshua Wong jailed for 10 years "
        "To play this video you need to enable javascript in your browser. "
        "This video cannot be played. The article says Wong was among hundreds detained "
        "under the national security law and describes the court decision in detail."
    )
    assert usable_text(b"<html></html>", text) is True


def test_js_only_video_wall_still_fails():
    text = (
        "BBC NewsTo play this video you need to enable javascript in your browser. "
        "Please enable javascript and cookies to continue. This page requires scripting."
    )
    assert usable_text(b"<html></html>", text) is False
