"""Every official-API recovery row is reachable, in the original order."""
from urllib.parse import urlsplit

from crawl.pipeline import _OFFICIAL_RECOVERY

# One representative URL per row, IN TABLE ORDER. Take each from the matching
# test in tests/integration/test_official_api_recovery.py
# (grep -n 'https://' tests/integration/test_official_api_recovery.py).
# Rows that file does not cover come from the matching unit test.
SAMPLES = (
    # 1. federalregister_api
    "https://www.federalregister.gov/documents/2026/11/05/2026-22623/"
    "certain-aluminum-foil-from-the-sultanate-of-oman",
    # 2. stackoverflow_api
    "https://stackoverflow.com/questions/11227809/why-is-processing-a-sorted-array-faster",
    # 3. hackernews_api
    "https://news.ycombinator.com/item?id=50390795",
    # 4. greenhouse_embed
    "https://boards.greenhouse.io/okta/jobs/7607491",
    # 5. greyhound_station (unit test: tests/unit/test_adapter_edges.py)
    "http://locations.greyhound.com/bus-stations/us/maryland/"
    "baltimore-downtown/bus-station-190036",
    # 6. mediaarts_sparql (unit test: tests/unit/test_adapter_edges.py)
    "https://mediaarts-db.artmuseums.go.jp/id/C484275",
    # 7. nytimes_social (unit test: tests/unit/test_adapter_edges.py)
    "https://www.nytimes.com/2026/11/05/world/americas/"
    "flavio-bolsonaro-florida-brazil.html",
    # 8. tegna_rss
    "https://www.12news.com/article/news/local/arizona/"
    "camp-verde-resident-recalls-coming-home-to-five-feet-of-water-"
    "after-evacuation/75-81524299-2c04-4239-8bd8-b104b8cb5a5e",
    # 9. news_rss
    "https://www.kxan.com/news/local/austin/test-article/",
    # 10. worldbank_api (unit test: tests/unit/test_adapter_edges.py)
    "https://data.worldbank.org/indicator/NY.GDP.MKTP.CD?locations=US",
    # 11. gbif_api (unit test: tests/unit/test_adapter_edges.py)
    "https://www.gbif.org/taxon/LYJJ",
    # 12. peerj_pmc (unit test: tests/unit/test_adapter_edges.py)
    "https://peerj.com/articles/21969",
    # 13. justice_api
    "https://www.justice.gov/usao-edpa/pr/north-carolina-man-and-pennsylvania-"
    "woman-charged-offenses-targeting-philadelphias",
    # 14. crossref_exact_url (unit test: tests/unit/test_adapter_edges.py)
    "https://jamanetwork.com/journals/jama/fullarticle/2856583",
    # 15. doi_path_crossref (unit test: tests/unit/test_adapter_edges.py)
    "http://iluminace.cz/doi/10.58193/ilu.1832.html",
    # 16. ojs_oai
    "https://cjos.histr.edu.ly/index.php/journal/article/view/2826",
    # 17. census_table (unit test: tests/unit/test_final4_routes.py)
    "https://data.census.gov/cedsci/table?g=040XX00US36&tid=DECENNIALPL2010.P2",
    # 18. npr_text (unit test: tests/unit/test_final4_routes.py)
    "https://www.npr.org/2026/11/21/nx-s1-6054139/"
    "court-rules-puerto-ricos-governor-can-fire-company-that-runs-troubled-power-grid",
    # 19. crossref_slug (unit test: tests/unit/test_final4_routes.py)
    "https://virtusinterpress.org/Earnings-management-and-ESG-The-impact-of-"
    "board-gender-diversity-in-an-emerging-market.html",
    # 20. crossref_metadata
    "https://www.science.org/doi/10.1126/science.275.5297.213",
    # 21. elife_api
    "https://elifesciences.org/articles/104923",
    # 22. elsevier_api (unit test: tests/unit/test_adapter_edges.py)
    "https://www.sciencedirect.com/science/article/pii/S0048969726008429",
    # 23. nrl_draw_api (unit test: tests/unit/test_adapter_edges.py)
    "https://www.nrl.com/draw/?competition=111&round=5&season=2027",
    # 24. first_party route (unit test: tests/unit/test_adapter_edges.py)
    "https://www.citizencafetlv.com/magazine/"
    "bring-them-home-a-song-from-the-heart/",
    # 25. openstreetmap (unit test: tests/integration/test_osm_geo.py)
    "https://www.openstreetmap.org/search?query=eiffel+tower",
)


def test_one_sample_per_row():
    assert len(SAMPLES) == len(_OFFICIAL_RECOVERY), "every row needs a sample"


def test_samples_hit_their_own_row_first():
    for i, sample in enumerate(SAMPLES):
        host = (urlsplit(sample).hostname or "").lower()
        hits = [j for j, (matches, *_rest) in enumerate(_OFFICIAL_RECOVERY) if matches(sample, host)]
        assert hits, f"sample {i} matches no row"
        assert hits[0] == i, f"sample {i} first matches row {hits[0]}, expected {i}"
