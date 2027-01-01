import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[2] / "bench" / "comprehensive" / "suites"))
import quality_metadata  # noqa: E402


def test_date_normalization():
    q = quality_metadata
    # ISO dates (plain and with time zones) -> plain YYYY-MM-DD
    assert q.normalize_date("2025-09-04") == "2025-09-04"
    assert q.normalize_date("2025-09-04T12:50:36+00:00") == "2025-09-04"
    assert q.normalize_date("2025-09-04T12:50:36Z") == "2025-09-04"
    # common human-readable forms -> the same ISO date
    assert q.normalize_date("Sep 4, 2025") == "2025-09-04"
    assert q.normalize_date("September 4, 2025") == "2025-09-04"
    assert q.normalize_date("4 Sep 2025") == "2025-09-04"
    assert q.normalize_date("2025/09/04") == "2025-09-04"
    assert q.normalize_date("09/04/2025") == "2025-09-04"
    # not dates, or impossible dates -> empty string
    assert q.normalize_date("not a date") == ""
    assert q.normalize_date("") == ""
    assert q.normalize_date("2025-02-30") == ""


def test_lang_code_mapping():
    q = quality_metadata
    # declared languages -> first ISO 639-1 code, case and region stripped
    assert q.normalize_lang("en-US") == "en"
    assert q.normalize_lang("fr_FR") == "fr"
    assert q.normalize_lang("de, en") == "de"
    assert q.normalize_lang("es-ES, en-US") == "es"
    assert q.normalize_lang("zh-Hans-CN") == "zh"
    assert q.normalize_lang("  fr   ") == "fr"
    assert q.normalize_lang("en") == "en"
    # non-ISO-639-1 tags, and no language at all -> empty string
    assert q.normalize_lang("eng") == ""
    assert q.normalize_lang("utf-8") == ""
    assert q.normalize_lang("") == ""
