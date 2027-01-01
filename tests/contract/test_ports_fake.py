import asyncio

import pytest
from _fakes import FakeExtractPort, FakeFetchPort

from crawl.ports import ExtractRecord, PortError


def test_fake_fetch_port_is_usable():
    port = FakeFetchPort({"https://example.test": b"<html>ok</html>"})
    record = asyncio.run(port.fetch("https://example.test"))
    assert record.status == 200
    assert b"ok" in record.body
    assert record.final_url == "https://example.test"


def test_fake_fetch_port_raises_typed_error():
    port = FakeFetchPort({})
    with pytest.raises(PortError):
        asyncio.run(port.fetch("https://missing.test"))


def test_fake_extract_port_is_usable():
    record = ExtractRecord(title="t", text="body")
    port = FakeExtractPort(record)
    assert port.extract(b"<html></html>", "https://x").title == "t"
