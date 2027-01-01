import pytest

from crawl._internal.merge import merge_records
from crawl.ports import ExtractRecord, PortError


def test_merge_schema_winner_and_valid_alias():
    surfaces = {
        "trafilatura": ExtractRecord(
            title="",
            text="short extracted body",
            markdown="short extracted body",
            tables=[{"rows": [["a"]]}],
            fields={"author": "Ada", "words": 42},
        ),
        "lxml": ExtractRecord(
            title="Lxml Title",
            text="",
            markdown="",
            tables=[],
            fields={"word_count": 7},
        ),
    }
    merged = merge_records(surfaces, aliases={"word_count": "words"})
    assert merged.title == "Lxml Title"
    assert merged.text == "short extracted body"
    assert merged.markdown == "short extracted body"
    assert merged.tables == [{"rows": [["a"]]}]
    assert merged.fields == {"author": "Ada", "word_count": 42}
    assert isinstance(merged.fields["word_count"], int)
    assert "words" not in merged.fields


def test_merge_schema_rejects_count_into_data_alias():
    with pytest.raises(PortError, match="count into data"):
        merge_records(
            {"trafilatura": ExtractRecord(fields={"word_count": 5})},
            aliases={"text": "word_count"},
        )
