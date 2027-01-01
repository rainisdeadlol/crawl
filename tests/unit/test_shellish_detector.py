"""The shellish detector must recognize challenge-wall interstitials.

Challenger r2 F4: with no browser installed (the documented default pip
install), a challenge wall's render failure was not recorded as render_error
because the wall's static text matched none of the shell markers, so the
error row lost the install command the README promises.
"""
from crawl.pipeline import _is_shellish_text


def test_challenge_wall_phrasings_are_shellish():
    assert _is_shellish_text("Just a moment...")
    assert _is_shellish_text("Verifying you are human. This may take a few seconds.")
    assert _is_shellish_text("Making sure you're not a bot")
    assert _is_shellish_text("Checking your browser before accessing")
    assert _is_shellish_text("Attention Required! | Cloudflare")
    assert _is_shellish_text("DDoS protection by ...")
    # Challenger r3-01: reCAPTCHA's canonical phrasing shipped as successful
    # content on a browser-less crawl because no marker matched it.
    assert _is_shellish_text("Please verify you are not a robot to continue.")
    assert _is_shellish_text("Confirm you are not a robot")


def test_normal_text_is_not_shellish():
    assert not _is_shellish_text("This domain is for use in documentation examples")
    assert not _is_shellish_text("")
    assert not _is_shellish_text("robots.txt disallows /admin for well-behaved crawlers")
