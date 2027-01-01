"""The extraction judge's verdict behavior, on committed synthetic cases.

A maintainer-side blind-audit corpus comparison uses CRAWL_BLIND_CORPUS when
it is set. Otherwise it runs against the committed synthetic corpus so the
public suite still exercises the comparison path.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from verify.local_judge import score

CORPUS = Path(
    os.environ.get("CRAWL_BLIND_CORPUS")
    or Path(__file__).with_name("blind_corpus.jsonl")
)


def test_blind_corpus_comparison_runs():
    assert CORPUS.exists(), f"blind corpus missing: {CORPUS}"
    rows = [json.loads(line) for line in CORPUS.read_text().splitlines() if line.strip()]
    assert rows, "corpus parsed to zero rows"
    verdicts = set()
    for row in rows:
        out = score(row.get("url", ""), row.get("text") or "")
        assert out["verdict"] in ("accessed", "not_accessed")
        verdicts.add(out["verdict"])
    assert verdicts == {"accessed", "not_accessed"}


def test_short_populated_filing_is_accessed():
    from verify.local_judge import score

    url = (
        "https://www.sec.gov/Archives/edgar/data/1493761/"
        "000119312526450111/tbch-20260930.htm"
    )
    text = (
        "UNITED STATES SECURITIES AND EXCHANGE COMMISSION FORM 10-Q "
        "For the quarterly period ended September 30, 2026. "
        "The registrant declared a quarterly cash dividend and reported "
        "financial results in the attached statements and exhibits."
    )
    out = score(url, text)
    assert out['verdict'] == 'accessed'
    assert out['identity'] >= 3


def test_short_shell_with_id_is_not_accessed():
    from verify.local_judge import score

    url = "https://news.ycombinator.com/item?id=50302636"
    text = "Guidelines FAQ Lists API Security Legal Apply | login | " * 25
    out = score(url, text)
    assert out['verdict'] != 'accessed'


def test_long_page_with_incidental_barrier_word_is_accessed():
    from verify.local_judge import score

    text = ("BBC News article about a legal case. " * 200) + " cookies captcha "
    out = score("https://www.bbc.co.uk/news/articles/c8kgee9yxvn7o", text)
    assert out['verdict'] == 'accessed'


def test_short_markdown_doc_with_two_url_tokens_is_accessed():
    from verify.local_judge import score

    text = (
        "Terraform v5 Provider is now generally available.\n"
        "Cloudflare's [v5 Terraform Provider](https://example.test) is available. "
        "The provider now generates Terraform resources from OpenAPI schemas. "
        "This change aligns the Terraform provider with the Cloudflare SDK "
        "and API documentation. Existing resources remain supported."
    )
    out = score(
        "https://developers.cloudflare.com/changelog/post/2025-02-03-terraform-v5-provider/",
        text,
    )
    assert out['verdict'] == 'accessed'


def test_table_only_sec_filing_is_accessed():
    from verify.local_judge import score

    url = (
        "https://www.sec.gov/Archives/edgar/data/1870940/"
        "000187094026000055/airs-20260930.htm"
    )
    text = (
        "| (State or other jurisdiction) | (I.R.S. Employer Identification No.) |\n"
        "| (Address of principal executive offices) | (Zip Code) |\n"
        "| Title of each class | Trading Symbol(s) | Name of exchange |\n"
        + "| Common stock | AIRS | NASDAQ | balance sheet assets liabilities |\n" * 40
    )
    out = score(url, text)
    assert out['verdict'] == 'accessed'


def test_non_latin_article_prose_counts_as_content():
    from verify.local_judge import score

    url = "https://www.jagonews24.com/m/sports/cricket/1103939"
    text = (
        "এক সময় ক্রিকেটই ছেড়ে দিতে চেয়েছিলাম: তাওহিদ হৃদয়\n"
        "তার জন্ম ও বেড়ে ওঠা বগুড়া শহরের মালতিনগরে; কিন্তু তাওহিদ হৃদয় সেই ছোটবেলা থেকেই ঈদ করেন দাদার বাড়িতে। "
        "সেটাও খুব দূরে নয়- বগুড়া শহর থেকে ২০-২২ কিলোমিটার দূরে; গ্রামের পরিবেশে বড় হওয়া তাওহিদ.practice cricket "
        "and learned from local coaches before joining the national team. " * 20
    )
    out = score(url, text)
    assert out['verdict'] == 'accessed'


def test_populated_doi_publication_record_counts_as_content():
    from verify.local_judge import score

    url = "https://ojs.gfpress.org/jrmhs/article/view/403"
    text = (
        "Paradigm Evolution of Endoscopic Management for Esophagogastric Variceal Bleeding in Cirrhosis\n"
        "DOI: [https://doi.org/10.65196/900gka71](https://doi.org/10.65196/900gka71)\n"
        "Keywords: cirrhosis; esophagogastric varices; endoscopic management\n"
        "Published 2026 by the journal. Abstract and article details are available."
    )
    out = score(url, text)
    assert out['verdict'] == 'accessed'
