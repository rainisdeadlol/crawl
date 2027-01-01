"""Regression: WAF script marker must be corroborated."""
from crawl.adapters.flaresolverr import is_challenge


def test_bundle_marker_alone_is_not_a_wall():
    body = b"<html><body><h1>Security notes</h1><p>The app calls triggerInterstitialChallenge in its source.</p></body></html>"
    assert is_challenge(body) is False


def test_bundle_marker_with_route_is_a_wall():
    body = b"<html><body>triggerInterstitialChallenge(); xhr.open('/_sec/verify?provider=interstitial');</body></html>"
    assert is_challenge(body) is True


def test_cloudflare_managed_challenge_copy_is_a_wall():
    # Captured 2026-12-28 from the TRACE v6 dec-18 sample: 23 rows shipped
    # this 200-carried interstitial as successful content because none of
    # the pre-existing markers matched its copy.
    body = (
        b"<!DOCTYPE html><html><head><title>perspectives.pp.ua</title></head><body>"
        b"perspectives.pp.ua\nPerforming security verification\n"
        b"This website uses a security service to protect against malicious bots. "
        b"This page is displayed while the website verifies you are not a bot."
        b"</body></html>"
    )
    assert is_challenge(body) is True


def test_security_verification_copy_in_a_real_article_is_not_a_wall():
    # A page quoting only one of the new phrases stays content (two-marker rule).
    body = (
        b"<html><body><article><h1>On bot mitigation</h1>"
        b"<p>The widget shows 'Performing security verification' while it works.</p>"
        b"<p>Long real article text follows so the document is not a stub.</p>"
        b"</article></body></html>"
    )
    assert is_challenge(body) is False
