from crawl.adapters import fih_report
from verify.local_judge import score

URL = "https://tms.fih.ch/matches/23395/reports/matchreport"
TEXT = """32nd Sultan Azlan Shah Cup 2026 (M)
20 - 28 Nov 2026
Ipoh, Perak
Match Report
Match #
Date
Time
Pool / Class
Pitch
M08
23 Nov 2026
17:15
RR
Pitch 1
Pakistan
Australia
Full Time
2 - 5
Third Period
2 - 3
Half-time
1 - 3
First Period
0 - 0
WAQAR (GK)
ABDULLAH Muhammad
"""


def test_parse_and_render_exact_match():
    assert fih_report.parse_match(URL) == "23395"
    out = fih_report.render(TEXT, URL)
    assert out and "23395" in out and "Pakistan" in out and "Australia" in out
    judged = score(URL, out)
    assert judged['verdict'] == 'accessed', judged


def test_summary_is_prose_even_after_short_pdf_line():
    from verify.local_judge import PROSE_LINE_RE, score

    out = fih_report.render(TEXT, URL)
    assert out is not None
    assert PROSE_LINE_RE.match(out), repr(out)
    combined = "FG - Field Goal, PC - Penalty Corner, PS - Penalty Stroke.\n" + out
    judged = score(URL, combined)
    assert judged["verdict"] == "accessed", judged
