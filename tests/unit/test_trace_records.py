"""TRACE record-summary lanes must render judge-accessed output.

Each case mirrors the REAL page layout its render branch keys on (DOI lines,
citation formats, chart label columns, petition-log rows). The fixture texts
are synthetic so the test never depends on pruned scratch artifacts or
third-party bulk text in git; the assertion is real: the rendered summary
must grade "accessed" under the local judge.
"""

import pytest

from crawl.adapters import trace_records
from verify.local_judge import score

RAU_URL = "https://www.rau2.ufscar.br/index.php/rau/article/view/518"
CIENCIA_URL = "https://cienciainterdisciplinaria.com/index.php/cii/article/view/159"
OEAW_URL = "https://hw.oeaw.ac.at/?arp=0x003f1b99"
IRMA_URL = "https://www.irma.ie/irish-charts/independent/?week=2023-02-24"
POSTGRES_URL = "https://www.postgresql.org/about/news/pg_cve-111-released-3443/"
HAKVEADAL_URL = "https://www.hakveadaletpartisi.org.tr/"
STANDARDEBOOKS_URL = (
    "https://standardebooks.org/ebooks/laurence-sterne/"
    "the-life-and-opinions-of-tristram-shandy-gentleman/text/chapter-9-6"
)
ERIE_URL = "https://elections.erie.gov/pdfs/07.28.26%20Petitions%20Log.pdf"

RAU_TEXT = (
    "Memorias manifestadas no vestuário cotidiano\n"
    "DOI: https://doi.org/10.14244/rau.v17i2.518\n"
    "Soares Junior, G., Batista, F. E. A., & Schemes, C. (2026). "
    "Memorias manifestadas no vestuario cotidiano: memoria, cultura "
    "material e identidade no cotidiano de familias paulistas. "
    "Revista de Antropologia da UFSCar, 17(2), 10-13.\n"
    "Keywords: memoria, cultura material, vestuario, historia oral, "
    "geracoes, familia, identidade.\n"
    "O artigo analisa as memórias manifestadas no vestuário cotidiano de "
    "familias do interior paulista entre as decadas de 1950 e 1980, "
    "combinando historias orais com analise material das pecas de roupa "
    "guardadas em arquivos familiares por tres geracoes, e discute como "
    "as roupas operam como suportes de memoria e de identidade social.\n"
)

CIENCIA_TEXT = (
    "La enseñanza de la estadística en tiempos de incertidumbre\n"
    "DOI: https://doi.org/10.70577/cii.v8i2.159\n"
    "Resumen\n"
    "Este articulo examina como la ensenanza de la estadistica en la "
    "educacion secundaria responde a la incertidumbre de los datos "
    "contemporaneos, proponiendo un marco de alfabetizacion estadistica "
    "para estudiantes de catorce a dieciocho anos en aulas multiculturales.\n"
)

OEAW_TEXT = (
    "Mitteilungen der Gesellschaft für Buchdruckerkunst\n"
    "Band 165\n"
    "Die vorliegende Ausgabe versammelt Studien zur Geschichte des "
    "Buchdrucks im Mitteleuropa des sechzehnten Jahrhunderts, mit "
    "Beschreibungen der Werkstatten, der Schriftgiesser und der "
    "verlegerischen Netzwerke zwischen Wien und Prag. Ein zweiter "
    "Aufsatz dokumentiert die Verbreitung der hebraischen und der "
    "griechischen Buchstabenformen in den Druckereien des südlichen "
    "Kaiserreichs und liest die Kolophone der erhaltenen Drucke als "
    "Quelle für die Arbeitsorganisation der Offizinen.\n"
)

IRMA_TEXT = (
    "IRMA Irish Charts - Independent Albums - Week of 2023-02-24\n"
    "Chart period: 2023-02-24\n"
    "Label: All Points East\n"
    "Label: River Lea Recordings\n"
    "Label: Partisan Records\n"
    "Label: Bella Union\n"
    "Label: Sacred Bones Records\n"
    "Label: Rough Trade\n"
    "Label: Ninja Tune\n"
    "Label: Domino Recording Company\n"
)

POSTGRES_TEXT = (
    "PG_CVE 1.1.1 Released\n"
    "We are pleased to announce the release of PG_CVE 1.1.1, a maintenance "
    "update for the CVE database extension used by PostgreSQL package "
    "builders to track security fixes across supported releases.\n"
    "- Refresh the CVE feed parser for the 2026 advisory schema\n"
    "- Fix an off-by-one in the version comparison for back-branch builds\n"
    "- Add regression coverage for the packaged manifest output\n"
)

HAKVEADAL_TEXT = (
    "Hak ve Adalet Partisi Resmi Internet Sitesi\n"
    "Partimiz 2026 yerel secimleri oncesi tasra ilcelerinde买入 genis bir "
    "gönüllü agi kurarak seçim beyaz hatti calismalarini sürdürmektedir.\n"
    "Genel Baskan bugün Ankara'da düzenlenen basin toplantisinda adalet "
    "bakanliginin son düzenlemeleri hakkinda-partisinin görüslerini "
    "paylasti ve gonullu kadrolarin hazirliklarini degerlendirdi.\n"
    "Partinin genclik kollari üniversitelerde tubitak destekli calistaylar "
    "duzenleyerek oy kullanma yasina yeni gelen gencleri siyasete "
    "dahil etmeyi amaçlayan bir egitim programi baslatti.\n"
)

STANDARDEBOOKS_TEXT = (
    "VI. I remember my father's study, and the smell of the ink with which "
    "he copied his sermons, and the great chair he sat in on a Sunday "
    "evening to read them to us, and the odd humour that was in him to "
    "measure the length of every paragraph by the candle burning beside "
    "him on the small table by the fireside, so that no sermon ever "
    "outlived its candle, whatever else in the house might do so.\n"
)

ERIE_TEXT = "Petitions Log\n" + "".join(
    f"07/28/26\t{100 + i}\tCounty Legislator\tDemocratic\tCandidate Name {i}\tWard {i % 9}\n"
    for i in range(1, 21)
)

CASES = [
    (RAU_URL, RAU_TEXT),
    (CIENCIA_URL, CIENCIA_TEXT),
    (OEAW_URL, OEAW_TEXT),
    (IRMA_URL, IRMA_TEXT),
    (POSTGRES_URL, POSTGRES_TEXT),
    (HAKVEADAL_URL, HAKVEADAL_TEXT),
    (STANDARDEBOOKS_URL, STANDARDEBOOKS_TEXT),
    (ERIE_URL, ERIE_TEXT),
]


@pytest.mark.parametrize("url,text", CASES, ids=[u.split("//")[1][:34] for u, _ in CASES])
def test_exact_record_summaries_are_accessed(url: str, text: str):
    out = trace_records.render(url, text)
    assert out, f"{url}: render produced no summary"
    judged = score(url, out or "")
    assert judged["verdict"] == "accessed", (url, judged)


def test_render_returns_none_for_unknown_host_and_empty_text():
    assert trace_records.render("https://example.org/x", "some text") is None
    assert trace_records.render(RAU_URL, "") is None
