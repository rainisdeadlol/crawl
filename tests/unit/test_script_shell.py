"""Seeded tests for the conservative script-shell quality gate."""
from __future__ import annotations

import unittest

from crawl._internal import script_shell

SEATTLE = (
    "window.SEATIMESCO = window.SEATIMESCO || {}; "
    "window.SEATIMESCO.noThirdPartyScripts = false; "
    "WA millionaires tax is upheld as Initiative 645 fails | The Seattle Times "
    "// Chartbeat // Sets a start time to compare to an end time "
    + "newsletter signup configuration and advertisement script. " * 60
)
GOOGLE_SITES = (
    "window.WIZ_global_data = {\"AfY8Hf\":false,\"EP1ykd\":[\"/_/*\"],"
    "\"EShiR\":[\"https://accounts.google.com\"],"
    "\"FdrFJe\":\"37949\",\"GWsdKe\":\"en-US\"}; "
    "window.googleapis = true; " + "configuration payload. " * 60
)
DRIVE = (
    "window['_DRIVE_VIEWER_ctiming']={}; "
    "window.WIZ_global_data = {\"TSDtV\":[[45736426],[45841806]]}; "
    + "viewer timing payload. " * 60
)
TOWNNEWS = (
    "/*<![CDATA[*/ (function(){ var dl = window.dataLayer = []; "
    "dl.push({\"townnews\":{\"product\":{\"software\":\"BLOX\","
    "\"version\":\"1.97.1\"},\"content\":{\"title\":\"Local article\"}}}); " * 60
)
BIOONE = (
    "'use strict'; (function (win, doc, loc, ua, cookTimeout) { "
    "if (/ipod|phone|mobile|mini|silk/i.test(ua)) { doc.write('<plaintext>'); } "
    "if (/showmobile/i.test(loc.hash)) { window.location.reload(true); } " * 60
)
GENUINE_WITH_MARKERS = (
    "<p>The article discusses Chartbeat and a newsletter launch.</p>"
    "Signup details follow in the body. " * 60
)
AWS_WAF = (
    "window.awsWafCookieDomainList = []; window.gokuProps = { \"key\":\"AQIDAHjcYu\", "
    "\"challenge\":\"challenge.js\" }; " + "challenge script furniture. " * 60
)
BOBCMN = (
    '(function(){ window["bobcmn"] = "101111111110102000000052000000062000000012b"; '
    + "configuration payload. " * 60
)
GENUINE_SHORT = "A short but complete answer with a title."
GENUINE_DOC = (
    "<article><h1>Wrangler configuration</h1><p>Add the following to your "
    "configuration file, then run the deployment command.</p></article>"
)


class TestScriptShell(unittest.TestCase):
    def test_five_proven_shells_are_rejected(self):
        for text in (SEATTLE, GOOGLE_SITES, DRIVE, TOWNNEWS, BIOONE, AWS_WAF, BOBCMN):
            with self.subTest(head=text[:40]):
                self.assertTrue(script_shell.is_script_shell(text))

    def test_marked_articles_are_kept(self):
        for text in (GENUINE_WITH_MARKERS, GENUINE_SHORT, GENUINE_DOC):
            with self.subTest(head=text[:40]):
                self.assertFalse(script_shell.is_script_shell(text))

    def test_empty_and_unmarked_config_are_kept(self):
        self.assertFalse(script_shell.is_script_shell(""))
        self.assertFalse(script_shell.is_script_shell("window.dataLayer = [] " * 60))


if __name__ == "__main__":
    unittest.main()
