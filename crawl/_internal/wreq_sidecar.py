"""The wreq sidecar client: a unix-socket transport to the wreqd fetch daemon.

The daemon is a persistent Chrome-shaped HTTP client (the wreq library); this
module speaks its line-JSON protocol. Availability is the socket's existence
(CRAWL_WREQ_SOCKET names it); any failure falls back to the curl_cffi path, so
the sidecar can never turn a fetchable page into an error.
"""
from __future__ import annotations

import base64
import json
import socket


class WreqSidecarError(RuntimeError):
    pass


class WreqSidecar:
    """A persistent unix-socket client for the wreqd fetch daemon."""

    def __init__(self, socket_path: str, timeout: float = 30.0) -> None:
        self.socket_path = socket_path
        self.timeout = timeout
        self._sock: socket.socket | None = None

    def _connect(self) -> socket.socket:
        if self._sock is None:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.settimeout(self.timeout)
            sock.connect(self.socket_path)
            self._sock = sock
        return self._sock

    def close(self) -> None:
        if self._sock is not None:
            self._sock.close()
            self._sock = None

    def _exchange(self, request: bytes) -> bytes:
        sock = self._connect()
        sock.sendall(request)
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = sock.recv(65536)
            if not chunk:
                raise WreqSidecarError("the daemon closed the connection")
            buf += chunk
        return buf

    def fetch(self, url: str, max_bytes: int = 0, headers: dict[str, str] | None = None) -> dict:
        """One fetch: {"status", "final_url", "headers", "body", "truncated", "ms"}."""
        payload: dict = {"url": url, "headers": headers or {}}
        if max_bytes:
            payload["max_bytes"] = max_bytes
        request = json.dumps(payload).encode() + b"\n"
        try:
            buf = self._exchange(request)
        except OSError:
            # one reconnect retry: the daemon may have restarted
            self.close()
            buf = self._exchange(request)
        reply = json.loads(buf)
        if reply.get("error"):
            raise WreqSidecarError(str(reply["error"])[:200])
        return {
            "status": int(reply.get("status") or 0),
            "final_url": reply.get("final_url") or url,
            "headers": reply.get("headers") or {},
            "body": base64.b64decode(reply.get("body_b64") or ""),
            "truncated": bool(reply.get("truncated")),
            "ms": reply.get("ms"),
        }
