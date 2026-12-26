"""SEC-03 / SEC-04 regression tests for the currency API.

SEC-03: the rate limiter keyed on `CF-Connecting-IP` / `X-Forwarded-For` from
any caller, so a client could rotate that header on every request and receive a
fresh quota each time (10/min for the historical endpoint). Forwarded headers
are now honoured only when the direct socket peer is a listed trusted proxy.

SEC-04: CORS was configured with `allow_credentials=True` although nothing in
this API authenticates with cookies or HTTP auth; it is off by default now.
"""

from __future__ import annotations

import asyncio

import pytest
from starlette.requests import Request
from starlette.responses import JSONResponse

from app import main
from app.core.config import settings

HISTORICAL = "/v1/rates/historical"


def make_request(peer: str | None, headers: dict[str, str], path: str = HISTORICAL) -> Request:
    raw_headers = [(key.lower().encode(), value.encode()) for key, value in headers.items()]
    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": raw_headers,
        "client": (peer, 51234) if peer else None,
        "server": ("testserver", 80),
    }
    return Request(scope)


class FakeRedis:
    """Only the two commands the limiter uses, in memory."""

    def __init__(self) -> None:
        self.counts: dict[str, int] = {}

    async def incr(self, key: str) -> int:
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]

    async def expire(self, key: str, seconds: int) -> bool:
        return True


async def _ok(_request: Request) -> JSONResponse:
    return JSONResponse({"success": True, "data": {"ok": True}})


def run_limiter(request: Request) -> JSONResponse:
    return asyncio.run(main.rate_limit_middleware(request, _ok))


@pytest.fixture()
def limiter(monkeypatch: pytest.MonkeyPatch) -> FakeRedis:
    fake = FakeRedis()

    async def fake_get_redis():
        return fake

    monkeypatch.setattr(main, "get_redis_client", fake_get_redis)
    monkeypatch.setattr(settings, "TRUSTED_PROXIES", "")
    return fake


def statuses_for(requests) -> list[int]:
    return [run_limiter(request).status_code for request in requests]


class TestRateLimitIdentity:
    def test_a_rotating_cf_connecting_ip_cannot_mint_fresh_buckets(self, limiter):
        requests = [
            make_request("203.0.113.9", {"CF-Connecting-IP": f"198.51.100.{i + 1}"})
            for i in range(12)
        ]
        statuses = statuses_for(requests)

        assert statuses[:10] == [200] * 10
        assert statuses[10:] == [429] * 2
        # One bucket exists, keyed on the socket peer the caller cannot choose.
        assert list(limiter.counts) == [f"ratelimit:203.0.113.9:{HISTORICAL}"]
        assert limiter.counts[f"ratelimit:203.0.113.9:{HISTORICAL}"] == 12

    def test_a_rotating_x_forwarded_for_cannot_mint_fresh_buckets(self, limiter):
        requests = [
            make_request("203.0.113.9", {"X-Forwarded-For": f"198.51.100.{i + 1}"})
            for i in range(12)
        ]
        statuses = statuses_for(requests)

        assert statuses[:10] == [200] * 10
        assert statuses[10:] == [429] * 2

    def test_the_socket_peer_is_the_identity_without_a_trusted_proxy(self, limiter):
        request = make_request(
            "203.0.113.9",
            {"CF-Connecting-IP": "198.51.100.1", "X-Forwarded-For": "198.51.100.2"},
        )
        assert main.get_client_ip(request) == "203.0.113.9"

    def test_a_malformed_forwarded_header_falls_back_to_the_peer(self, limiter):
        request = make_request("203.0.113.9", {"CF-Connecting-IP": "not-an-ip"})
        assert main.get_client_ip(request) == "203.0.113.9"


class TestTrustedProxyHandling:
    def test_a_declared_trusted_proxy_has_its_client_header_honoured(self, monkeypatch):
        monkeypatch.setattr(settings, "TRUSTED_PROXIES", "203.0.113.0/24")
        request = make_request("203.0.113.9", {"CF-Connecting-IP": "198.51.100.7"})
        assert main.get_client_ip(request) == "198.51.100.7"

    def test_the_x_forwarded_for_chain_is_walked_from_the_right(self, monkeypatch):
        monkeypatch.setattr(settings, "TRUSTED_PROXIES", "203.0.113.0/24,10.0.0.0/8")
        # Leftmost entry is caller-supplied junk; the rightmost address that is
        # not another trusted proxy is the client the outermost trusted hop saw.
        request = make_request(
            "203.0.113.9",
            {"X-Forwarded-For": "1.2.3.4, 198.51.100.7, 10.1.2.3, 203.0.113.9"},
        )
        assert main.get_client_ip(request) == "198.51.100.7"

    def test_a_trusted_proxy_at_a_different_port_is_still_the_same_host(self, monkeypatch):
        monkeypatch.setattr(settings, "TRUSTED_PROXIES", "203.0.113.9")
        request = make_request("203.0.113.9", {"X-Forwarded-For": "198.51.100.3"})
        assert main.get_client_ip(request) == "198.51.100.3"

    def test_garbage_in_trusted_proxies_is_ignored_without_crashing(self, monkeypatch):
        monkeypatch.setattr(settings, "TRUSTED_PROXIES", "not-a-cidr, ,203.0.113.0/24")
        request = make_request("203.0.113.9", {"X-Forwarded-For": "198.51.100.4"})
        assert main.get_client_ip(request) == "198.51.100.4"


class TestCorsCredentials:
    def test_credentials_are_off_by_default(self):
        assert settings.CORS_ALLOW_CREDENTIALS is False

        headers = main.get_cors_headers(
            make_request("203.0.113.9", {"Origin": "http://localhost:5173"})
        )
        assert headers.get("Access-Control-Allow-Origin") == "http://localhost:5173"
        assert "Access-Control-Allow-Credentials" not in headers

    def test_credentials_only_appear_when_explicitly_enabled(self, monkeypatch):
        monkeypatch.setattr(settings, "CORS_ALLOW_CREDENTIALS", True)
        headers = main.get_cors_headers(
            make_request("203.0.113.9", {"Origin": "http://localhost:5173"})
        )
        assert headers.get("Access-Control-Allow-Credentials") == "true"

    def test_an_untrusted_origin_gets_no_cors_headers(self):
        headers = main.get_cors_headers(
            make_request("203.0.113.9", {"Origin": "https://attacker.example"})
        )
        assert headers == {}
