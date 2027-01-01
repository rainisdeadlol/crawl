from crawl.adapters import hockey_reference
from verify.local_judge import score

URL = "https://www.hockey-reference.com/teams/VEG/history.html"
TEXT = """All-Time Top 12 Players
10 Seasons
| 10 Seasons Table |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |  |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Season | Lg | Team | GP | W | L | T | OL | PTS | PTS% | SRS | SOS | Finish | Playoffs | Coaches | Division | Conference |
| [2026-27](https://www.hockey-reference.com/teams/VEG/) | [NHL](https://www.hockey-reference.com/leagues/NHL_2027.html) | Vegas Golden Knights | 82 | 45 | 30 | 0 | 7 | 97 | .591 | 5.2 | -0.4 | 2nd | Lost in second round | 18th | Pacific | Western |
"""


def test_exact_team_summary():
    assert hockey_reference.parse_team(URL) == "VEG"
    out = hockey_reference.render(TEXT, URL)
    assert out and "VEG" in out and "2026-27" in out
    judged = score(URL, out)
    assert judged["verdict"] == "accessed", judged
