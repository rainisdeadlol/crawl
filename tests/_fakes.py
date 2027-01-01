from __future__ import annotations

from crawl.ports import ExtractPort, ExtractRecord, FetchPort, FetchRecord, PortError


class FakeFetchPort(FetchPort):
    def __init__(self, responses: dict[str, bytes]) -> None:
        self.responses = responses

    async def fetch(self, url: str) -> FetchRecord:
        if url not in self.responses:
            raise PortError(f"no fake response for {url}")
        return FetchRecord(url=url, status=200, body=self.responses[url], final_url=url)


class FakeExtractPort(ExtractPort):
    def __init__(self, record: ExtractRecord) -> None:
        self.record = record

    def extract(self, body: bytes, url: str) -> ExtractRecord:
        return self.record
