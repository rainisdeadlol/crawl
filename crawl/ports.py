from __future__ import annotations

from typing import Any

from crawl.schema import ExtractRecord, FetchRecord
from crawl.schema import PortError as PortError


class FetchPort:
    async def fetch(self, url: str) -> FetchRecord:
        raise NotImplementedError


class ExtractPort:
    def extract(self, body: bytes, url: str) -> ExtractRecord:
        raise NotImplementedError


class CachePort:
    def get(self, key: str) -> FetchRecord | None:
        raise NotImplementedError

    def get_provenance(self, key: str) -> dict[str, Any]:
        """Archive metadata for a replayed row; empty when unsupported."""
        return {}

    def put(
        self,
        key: str,
        record: FetchRecord,
        *,
        validators: dict[str, str] | None = None,
        provenance: dict[str, Any] | None = None,
        expires_at: float | None = None,
    ) -> None:
        raise NotImplementedError

    def get_result(self, key: str) -> dict[str, Any] | None:
        """Replayable extraction row (status/fields/errors); None when absent."""
        return None

    def put_result(
        self,
        key: str,
        *,
        status: str,
        fields: dict[str, Any],
        errors: list[str],
    ) -> None:
        """Store an extraction row; unsupported ports drop the write."""
        return None

    def index_get(self, url: str) -> dict[str, Any] | None:
        """Last stored body hash for a URL; None when there is no index row."""
        return None

    def index_put(
        self,
        url: str,
        body_hash: str,
        validators: dict[str, str] | None = None,
    ) -> None:
        """Record a URL's last stored body hash; unsupported ports drop it."""
        return None

    def close(self) -> None:
        raise NotImplementedError


class DiscoveryPort:
    def urls(self, seed: str) -> list[str]:
        raise NotImplementedError
