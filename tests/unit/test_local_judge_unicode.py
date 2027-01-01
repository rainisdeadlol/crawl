"""Unicode prose must count at the same thresholds as English prose."""
from __future__ import annotations

from verify.local_judge import score

KOREAN = (
    "객관식 추론 문항 400개를 생성해 모델 두 파일을 비교했습니다. "
    "두 파일은 원소 46.6억 개 중 23만 개만 다르고 최대 상대 차이는 bf16 정밀도의 약 1/25 였습니다. "
    "그런데 점수는 0.7744 대 0.7889, 약 1.4%p 차이로 갈렸습니다. "
    "같은 파일을 세 번 다시 재면 점수 범위가 0.17%p 였습니다. "
    "반올림 수준만 다른 파일 세 개는 범위가 약 1.2%p 였습니다. "
    "저희는 이 함정에 빠져 후보 하나를 기준선보다 개선했다고 보고했다가 철회했습니다. "
    "대책은 비슷한 모델끼리는 생성 없이 선택지 로그확률만 비교하는 결정론 채점을 쓰는 것입니다."
) * 2

CHINESE = (
    "梁园是广东省佛山市梁氏宅园的总称，由诗书名家梁蔼如、梁九华、梁九章及梁九图叔侄四人，"
    "于清嘉庆至道光年间陆续建成，主要由十二石斋、群星草堂、汾江草芦、寒香馆等多个部分组成，规模宏大。"
    "主体位于佛山市禅城区松风路先锋古道，其它位于松风路西贤里及升平路松桂里。"
    "梁园以湖水萦回、奇石巧布，并珍藏着历代书法家的名帖而闻名岭南。"
    "梁园与顺德清晖园、番禺余荫山房及东莞可园并称为清代广东四大名园，也是岭南园林的代表作之一。"
) * 3

EXACT_JOURNAL = """Научно-практический журнал “КООПЕРАЦИЯ”                                   №2(81)-2026 
195 
UOT 331 
Ramil Teyyub oğlu ӘLİYEV 
Azәrbaycan Respublikası Elm vә Tәhsil Nazirliyi 
İqtisadiyyat İnstitutunun aparıcı elmi işçisi, dosent 
art_7_7@example.test 
Orcid:0000-0002-9128-4111 
Sevda Faiq qızı MAHMUDOVA 
Azәrbaycan Respublikası Elm vә Tәhsil Nazirliyi 
İqtisadiyyat İnstitutunun böyük elmi işçisi 
msf_7_7@example.test 
Orcid:0000-0002-7318-2736 
https://doi.org/10.30546/4.71.730.02.2026.1195 
AZӘRBAYCANDA FӘRDİ SAHİBKARLIQ FӘALİYYӘTİNİN MÖVCUD VӘZİYYӘTİ 
VӘ YAXŞILAŞDIRILMASI İSTİQAMӘTLӘRİ 
Xülasә
Tәdqiqatın mәqsәdi regionlarda fәrdi sahibkarliğin inkişaf xüsusiyyәtlәrini tәhlil etmәkdir vә mövcud problemlәrin hәll yollarını göstәrmәkdir."""


def test_korean_prose_counts_as_content():
    out = score("https://dev.to/vidraft_lab/korean-article", KOREAN)
    assert out["verdict"] == "accessed", out


def test_chinese_prose_counts_as_content():
    out = score("https://ysln.ycwb.com/content/2022-11/08/content_41154822.html", CHINESE)
    assert out["verdict"] == "accessed", out


def test_exact_cyrillic_journal_prose_counts_as_content():
    out = score(
        "https://www.kooperasiya-journal.az/wp-content/uploads/2026/07/195.pdf",
        EXACT_JOURNAL,
    )
    assert out["verdict"] == "accessed", out


def test_unicode_does_not_rescue_js_config_shell():
    text = (
        '"use strict";function _typeof(t){return(_typeof="function"==typeof Symbol'
        "&&typeof Symbol.iterator?function(t){return typeof t}"
    ) * 20
    assert score("https://mededpublish.org/articles/16-189/v1", text)["verdict"] != "accessed"


def test_curly_quotes_and_dashes_count_as_prose():
    paragraph = (
        "Usually it’s ‘difficult second albums’ that gives fans the fear—"
        "ahead of a band’s comeback, but supporters have been plagued by "
        "facial hair for years, and the reviewers keep quoting the same joke. "
    )
    out = score(
        "https://www.nme.com/reviews/reviews-the-killers-7987-308538",
        paragraph * 5,
    )
    assert out["verdict"] == "accessed", out


def test_curly_punctuation_does_not_rescue_short_shell():
    text = "‘Loading…’ — please enable JavaScript and cookies—just a moment..."
    out = score("https://example.test/blocked", text)
    assert out["verdict"] != "accessed", out


def test_cyrillic_js_shell_is_still_rejected():
    text = (
        "function retry(){document.cookie=token;window.location.reload()} "
        "var config={challenge:'captcha',path:'/verify'};" * 12
    )
    out = score("https://example.test/challenge", text)
    assert out["verdict"] != "accessed", out


def test_populated_table_document_counts_as_accessed():
    rows = "\n".join(
        f"{i}|Runner {i}|Example Distributor|{i * 1000}|{i * 200}" for i in range(1, 40)
    )
    text = "Rank Title Distributor Sales Attendance\n" + rows
    out = score("https://example.org/reports/sales-2026.pdf", text)
    assert out["verdict"] == "accessed", out


def test_empty_table_shell_does_not_count_as_accessed():
    text = "| Rank | Title | Sales |\n|---|---|---|\n|  |  |  |\n" * 30
    out = score("https://example.org/reports/sales-2026.pdf", text)
    assert out["verdict"] != "accessed", out


def test_youtube_query_video_id_is_identity():
    from verify.local_judge import url_tokens

    ids, tokens = url_tokens("https://www.youtube.com/watch?v=GlvZYHYQuM4")
    assert "GlvZYHYQuM4" in ids, (ids, tokens)


def test_spotify_album_id_is_identity():
    from verify.local_judge import url_tokens

    ids, tokens = url_tokens("https://open.spotify.com/album/7Ak8oRBJlPCKQTqo5PcIBq")
    assert "7Ak8oRBJlPCKQTqo5PcIBq" in ids, (ids, tokens)


def test_plain_api_fact_lines_are_judgeable():
    youtube = (
        "YouTube video GlvZYHYQuM4 is titled The Last Island Part 1.\n"
        "The publishing channel is Neo-Orientalist on YouTube."
    )
    hn = (
        "Hacker News story 50400912 is titled It's never been easier to build a RollerCoaster Tycoon.\n"
        "The story was submitted by theahura and scored 1 point with 0 comments."
    )
    assert score("https://www.youtube.com/watch?v=GlvZYHYQuM4", youtube)["verdict"] == "accessed"
    assert score("https://news.ycombinator.com/item?id=50400912", hn)["verdict"] == "accessed"


def test_homepage_host_identity_counts_when_page_names_itself():
    text = (
        "Museums Victoria First Peoples Cultural Competency Program is a customised "
        "program designed to help shape how we think about and interact with history "
        "and cultures, and how we build meaningful relationships with one another."
    )
    out = score("https://museumsvictoria.com.au/", text)
    assert out["verdict"] == "accessed", out


def test_markdown_links_are_stripped_before_prose_check():
    from verify.local_judge import prose_lines

    text = (
        "The United States remained the world’s largest crude oil producer "
        "in 2025 according to our [International Energy Statistics]"
        "(https://www.eia.gov/international/data/world) database."
    )
    assert prose_lines(text), prose_lines(text)


def test_long_plain_job_text_counts_as_prose():
    from verify.local_judge import prose_lines

    text = (
        "Senior Software Engineer, Cloud Payments\nMongoDB’s mission is to empower innovators to "
        "create, transform and disrupt industries by unleashing the power of software "
        "and data.&nbsp;Cloud Payments helps make that possible by ensuring that usage "
        "of MongoDB Atlas becomes accurate, reliable revenue every day. " * 4
    )
    assert prose_lines(text), prose_lines(text)
    assert score("https://www.mongodb.com/careers/job/?gh_jid=8397699", text)["verdict"] == "accessed"


def test_columnar_pdf_table_counts_as_accessed():
    text = """RANK TÍTULO
TÍTULO ORIGINAL
DISTRIBUIDORA
SEM. CINES
RECAUDACIÓN
1
Bola negra, La
Bola negra, La
Elastica
7
371
1.007.157 €
-23%
123.595
2
Gato con sombrero, El
Cat in the Hat, The
Warner Bros
1
320
755.486 €
99.980
846.369 €
3
Ruega por nosotras
Ruega por nosotras
Elastica
1
287
467.782 €
65.154
472.458 €
"""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for i in range(12, 40):
        lines.extend([f"Title number {i}", f"Distributor {i}", str(i * 1000), f"{i * 250} €"])
    text = "\n".join(lines)
    out = score(
        "https://www.cultura.gob.es/dam/jcr:5d4fbc67-a2bc-4f8d-97d0-fbbe7f09e098/top-25-6-8-noviembre-2026.pdf",
        text,
    )
    assert out["verdict"] == "accessed", out


def test_short_js_lines_do_not_count_as_columnar_table():
    text = "\n".join(
        f"var config{i}={{key{i}:{i}}}; " * 5 for i in range(60)
    )
    out = score("https://example.test/blocked", text)
    assert out["verdict"] != "accessed", out


def test_short_catalog_record_id_counts_as_identity():
    from verify.local_judge import score

    text = (
        "Media Arts Database record C484275 is titled BASTARD. "
        "The Media Arts Database record C484275 is an animation video package series."
    )
    result = score("https://mediaarts-db.artmuseums.go.jp/id/C484275", text)
    assert result["verdict"] == "accessed"


def test_single_line_contents_table_counts_as_populated_table():
    from verify.local_judge import score

    cells = " | ".join(
        f"HEADLINES MARSHALL ISLANDS Story number {i} | {i}" for i in range(30)
    )
    text = f"Vol. 64 No. 3 ( Mar. 1, 1994) ## Contents | {cells} | |---|---|"
    assert score("https://nla.gov.au/nla.obj-342639376/view?sectionId=nla.obj-345677470", text)["verdict"] == "accessed"
