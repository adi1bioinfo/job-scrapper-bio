"""Safe HTTP client wrapper with size bounds and credential redaction."""

from __future__ import annotations

import re
from typing import Any

import requests
from curl_cffi import requests as curl_requests

DEFAULT_TIMEOUT = 15
MAX_RESPONSE_BYTES = 5 * 1024 * 1024  # 5 MB per response
DEFAULT_HEADERS = {
    "accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
    "accept-language": "en-US,en;q=0.9",
}

_CREDENTIAL_PATTERN = re.compile(r"(https?|socks5h?|socks4a?)://[^:@/\s]+:[^@/\s]+@")


def sanitize_error(error: object) -> str:
    """Scrub embedded proxy/URL credentials from exception text."""
    return _CREDENTIAL_PATTERN.sub(r"\1://***:***@", str(error))


class SafeHTTPResponse:
    """Minimal response wrapper returned by fetch_url."""

    def __init__(self, status_code: int, url: str, content: bytes) -> None:
        self.status_code = status_code
        self.url = url
        self.content = content

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")

    def json(self) -> Any:
        import json

        return json.loads(self.text)


def fetch_url(
    url: str,
    *,
    method: str = "GET",
    json_body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = DEFAULT_TIMEOUT,
    proxies: dict[str, str] | None = None,
    max_bytes: int = MAX_RESPONSE_BYTES,
) -> SafeHTTPResponse:
    """Fetch a URL using curl_cffi (Chrome TLS impersonation), falling back on non-timeout errors."""
    merged_headers = {**DEFAULT_HEADERS, **(headers or {})}
    try:
        with curl_requests.Session(impersonate="chrome") as session:
            resp = session.request(
                method,
                url,
                json=json_body,
                headers=merged_headers,
                timeout=timeout,
                proxies=proxies,
                allow_redirects=True,
            )
            content = resp.content[:max_bytes]
            return SafeHTTPResponse(resp.status_code, str(resp.url), content)
    except curl_requests.exceptions.Timeout:
        raise
    except Exception:
        with requests.Session() as session:
            resp = session.request(
                method,
                url,
                json=json_body,
                headers=merged_headers,
                timeout=timeout,
                proxies=proxies,
                allow_redirects=True,
            )
            content = resp.content[:max_bytes]
            return SafeHTTPResponse(resp.status_code, str(resp.url), content)
