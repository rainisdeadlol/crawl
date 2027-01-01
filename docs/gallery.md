# Gallery: the same command on hard pages

Real output from one `crawl --mode content` run on 2026-12-27. Every row is
shown, including the ones that failed: this is a sample of the hard end, not
the scoreboard. The archive row is intermittent: web.archive.org rate-limits
bursts, and the same command succeeds on a retry.

| Page | What is hard | Status | Text | First words |
|---|---|---|---:|---|
| https://en.wikipedia.org/wiki/Eiffel_Tower | article | ok | 66378 | Eiffel Tower \| Eiffel Tower \| \| \|---\|---\| \| Tour Eiffel (French) \| \| \| |
| https://en.wikipedia.org/wiki/List_of_largest_cities | article, list + tables | ok | 37917 | List of largest cities \| Part of a series on \| \| \| Human settlement \| |
| https://docs.python.org/3/library/asyncio-task.html | documentation | ok | 48201 | Coroutines and tasks This section outlines high-level asyncio APIs to work with coroutines and |
| https://arxiv.org/pdf/1706.03762 | PDF, arXiv paper | ok | 40407 | Provided proper attribution is provided, Google hereby grants permission to reproduce the tables and figures i |
| https://stackoverflow.com/questions/11227809/why-is-processing-a-sorted-array-faster-than-processing-an-unsorted-array | forum / Q&A | ok | 60381 | In this C++ code, sorting the data (before the timed region) makes the primary loop ~6x faster: #include <algo |
| https://news.ycombinator.com/ | listing, news | ok | 3925 | Hacker News new \| past \| comments \| ask \| show \| jobs \| |
| https://lwn.net/ | news | ok | 17410 | Welcome to LWN.net LWN.net is a reader-supported news site dedicated to producing the best coverage from withi |
| https://www.rei.com/c/hiking-boots | product grid | ok | 3148 | Skip to search resultsloaded 332 results Hiking Boots (332 products)Products (332)Sort: Best Match - |
| https://www.thomann.de/gb/fender_player_ii_strat_rw_bcg.htm | product page | ok | 6817 | Save during the period from 01-10-2026 up to and including 31-12-2026 on selected Fender Player II Models. The |
| https://web.archive.org/web/2024/https://example.com/ | archive replay (archive.org rate-limits bursts; the same command succeeds on a retry) | error | 0 | (empty) |
| https://www.openstreetmap.org/search?query=eiffel+tower | map URL (OSM lane) | ok | 190 | Tour Eiffel tower \| Tour Eiffel, 5, Avenue Anatole France, Quartier du Gros-Caillou, Paris 7e Arrondissement, |
| https://www.courtlistener.com/opinion/11053765/simmons-v-matthews/ | legal, AWS WAF wall | error | 0 | (empty) |
| https://www.espn.com/nfl/ | sports, wall | ok | 3493 | Following Customize ESPN ESPN Apps ESPN Sites Week 16 Scoreboard Top Headlines Follow all |

Run it yourself:

```bash
crawl --mode content <url>
```
