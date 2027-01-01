import crawl


def test_public_all_is_the_three_documented_entry_points():
    assert crawl.__all__ == ["crawl", "crawl_many", "crawl_frontier"]


def test_public_callables_are_the_documented_entry_points():
    public_callables = {
        name for name in dir(crawl)
        if not name.startswith("_") and callable(getattr(crawl, name))
    }
    assert public_callables == {"crawl", "crawl_many", "crawl_frontier"}


def test_no_legacy_engine_names():
    assert "crawl_page" not in dir(crawl)
    assert "ensemble" not in dir(crawl)
