"""The content_region C accelerator: selector identity vs the Python path."""

import pytest

from crawl._internal import content_region as cr

PAGES = {
    "main-article": """<html><head><title>t</title></head><body>
<nav class="nav-main"><a href="/a">A</a><a href="/b">B</a></nav>
<main><article class="post">
<h1>Headline here</h1>
<p>Alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu.</p>
<p>Omicron pi rho sigma tau upsilon phi chi psi omega final words here.</p>
</article></main>
<footer class="site-footer">copyright privacy terms contact sitemap</footer>
</body></html>""",
    "link-heavy-body": """<html><body>
<p><a href="1">one</a> <a href="2">two</a> <a href="3">three</a> tiny</p>
<article><p>Real content paragraph that wins on word count and density.
Enough prose to clear any floor and dominate the whole document.</p></article>
</body></html>""",
    "unicode-content": """<html><body><nav>меню навигация</nav>
<main><p>Привет мир данные система и для сети много слов здесь.</p>
<p>你好世界 数据系统 网络内容 更多文字 在这里。</p></main>
<footer>подвал ссылки</footer></body></html>""",
    "comments-inside": """<html><body>
<div class="wrap"><nav>x y z</nav>
<!-- a comment between elements -->
<article><p>Content sentence one with words. </p><!-- mid comment --><p>
Content sentence two with more words and depth.</p></article>
</div></body></html>""",
}


def test_c_selector_matches_python():
    if not cr._C_OK:
        pytest.skip("no content_region_c.so on this checkout")
    for name, page in PAGES.items():
        assert cr._detect_main_region_c(page) == cr._detect_main_region_py(page), name


def test_kill_switch(monkeypatch):
    monkeypatch.setenv("CRAWL_CONTENT_REGION_C", "0")
    # detect_main_region consults the flag each call
    page = PAGES["main-article"]
    assert cr.detect_main_region(page) == cr._detect_main_region_py(page)


def test_nonascii_attr_falls_back(monkeypatch):
    """A non-ASCII class/id sends the whole selection to Python (exact .lower())."""
    page = """<html><body><nav class="na\u00a0v">x y z</nav>
<main><p>Primary content paragraph with plenty of words to win.</p></main>
</body></html>"""
    monkeypatch.setenv("CRAWL_CONTENT_REGION_C", "1")
    if cr._C_OK:
        assert cr.detect_main_region(page) == cr._detect_main_region_py(page)
