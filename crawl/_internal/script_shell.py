"""Conservative script-shell rejection for extracted TRACE text.

A flagged body is JavaScript/config furniture with no article markup.
Each signature was observed in the blind red-team audit. The rule never
fires when <p> or <article> is present, so a genuine article that merely
mentions analytics or newsletter config is kept.
"""
from __future__ import annotations


def is_script_shell(text: str) -> bool:
    """True only for proven JS/config shells with no article markup."""
    low = text.lower()
    if "<p>" in low or "<article" in low or len(low) < 800:
        return False
    if "window.seatimesco" in low and "chartbeat" in low:
        return True
    if "wiz_global_data" in low and ("googleapis" in low or "_drive_viewer" in low):
        return True
    if "townnews" in low and "blox" in low and "software" in low:
        return True
    if "cooktimeout" in low and "showmobile" in low and "ipod|phone|mobile" in low:
        # The literal matches the alternation string shipped inside the
        # target's own inline device-detection regex, not a pattern of ours.
        return True
    if "window.awswafcookiedomainlist" in low and "gokuprops" in low:
        # AWS WAF challenge shell (HTTP 202): two vendor globals, seen on
        # engadget and espn rows the judge scored as zero-prose.
        return True
    if 'window["bobcmn"]' in low or "window['bobcmn']" in low:
        # Obfuscated bot-protection shell, seen on a 200 row whose whole
        # extracted text was the blob.
        return True
    return False
