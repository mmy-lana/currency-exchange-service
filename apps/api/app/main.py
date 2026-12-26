import logging
import ipaddress
import re
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from app.core.config import settings
from app.core.redis import close_redis_client, get_redis_client
from app.routes import convert, historical

logger = logging.getLogger("currency-exchange.main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # DEF-04: bind the shared Redis pool to the application lifecycle so the
    # socket pool is closed cleanly on process termination.
    await get_redis_client()
    yield
    await close_redis_client()


app = FastAPI(title=settings.PROJECT_NAME, lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_origin_regex=settings.CORS_ORIGIN_REGEX,
    # SEC-04: nothing here authenticates with cookies or HTTP auth, so
    # credentialed reads would only widen what a foreign origin can do.
    allow_credentials=settings.CORS_ALLOW_CREDENTIALS,
    allow_methods=["GET", "POST", "OPTIONS", "HEAD"],
    allow_headers=["Content-Type", "Authorization", "X-Requested-With", "X-Client-Timestamp"],
    expose_headers=["X-RateLimit-Limit", "X-RateLimit-Remaining", "X-RateLimit-Reset"],
)

app.include_router(convert.router, prefix=settings.API_V1_PREFIX)
app.include_router(historical.router, prefix=settings.API_V1_PREFIX)


@app.get("/health", tags=["Health"])
async def health_check():
    return {"status": "healthy"}


# ---------------------------------------------------------------------------
# SEC-01: dynamic CORS origin resolution for error envelopes.
#
# Starlette strips CORS headers whenever an unhandled exception bypasses
# CORSMiddleware. Echoing back the request's own Origin (after allow-list
# validation) keeps error responses consumable from every whitelisted origin,
# including 127.0.0.1 bindings and Vercel preview deployments.
# ---------------------------------------------------------------------------
_ORIGIN_REGEX = re.compile(settings.CORS_ORIGIN_REGEX) if settings.CORS_ORIGIN_REGEX else None


def _origin_is_trusted(origin: str) -> bool:
    return origin in settings.CORS_ORIGINS or bool(_ORIGIN_REGEX and _ORIGIN_REGEX.match(origin))


def get_cors_headers(request: Request) -> dict:
    origin = request.headers.get("origin")
    if origin and _origin_is_trusted(origin):
        headers = {
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Methods": "GET, POST, OPTIONS, HEAD",
            "Access-Control-Allow-Headers": "Content-Type, Authorization, X-Requested-With, X-Client-Timestamp",
        }
        if settings.CORS_ALLOW_CREDENTIALS:
            headers["Access-Control-Allow-Credentials"] = "true"
        return headers
    # No origin header (server-to-server or curl) or untrusted origin: omit
    # CORS headers entirely rather than reflecting an unvalidated value.
    return {}


def _error_envelope(code: str, message: str) -> dict:
    return {
        "success": False,
        "data": None,
        "error": {"code": code, "message": message},
        "meta": {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "cached": False,
            "cacheTtlSeconds": 0,
        },
    }


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    if isinstance(exc.detail, dict):
        code = exc.detail.get("code", "HTTP_ERROR")
        message = exc.detail.get("message", "Request failed.")
    else:
        code = "HTTP_ERROR"
        message = str(exc.detail)
    headers = dict(exc.headers or {})
    headers.update(get_cors_headers(request))
    return JSONResponse(
        status_code=exc.status_code,
        content=_error_envelope(code, message),
        headers=headers,
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=422,
        content=_error_envelope("VALIDATION_ERROR", "Request validation failed."),
        headers=get_cors_headers(request),
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    logger.exception("Unhandled server exception on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content=_error_envelope("INTERNAL_SERVER_ERROR", "An unexpected server error occurred."),
        headers=get_cors_headers(request),
    )


# ---------------------------------------------------------------------------
# SEC-02: Redis-backed fixed-window rate limiting for public API routes.
#
# Keys: ratelimit:{client_ip}:{route_path}. Limits per architecture contract:
# 60 req/60s for /v1/convert, 10 req/60s for /v1/rates/historical. Redis
# outages fail open with a warning so the API remains functional offline.
# ---------------------------------------------------------------------------
RATE_LIMITS = {
    "/v1/convert": 60,
    "/v1/rates/historical": 10,
}
RATE_LIMIT_WINDOW_SECONDS = 60


def _error_response(request: Request, status: int, code: str, message: str, headers: dict) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content=_error_envelope(code, message),
        headers=headers,
    )


def _parse_ip(value: str | None) -> str | None:
    """Return the canonical form of an IP literal, or None."""
    if not value:
        return None
    try:
        return str(ipaddress.ip_address(value.strip().strip("[]")))
    except ValueError:
        return None


def _trusted_proxy_networks() -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    """Networks listed in `TRUSTED_PROXIES` (comma-separated IPs / CIDRs).

    Read on every call rather than cached so a test (or an operator reloading
    the process with another env) sees the current value; the list is tiny.
    """
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for part in (settings.TRUSTED_PROXIES or "").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            networks.append(ipaddress.ip_network(part, strict=False))
        except ValueError:
            logger.warning("TRUSTED_PROXIES entry %r is not an IP or CIDR; ignored", part)
    return networks


def _peer_is_trusted_proxy(peer: str | None) -> bool:
    peer_ip = _parse_ip(peer)
    if peer_ip is None:
        return False
    address = ipaddress.ip_address(peer_ip)
    return any(address in network for network in _trusted_proxy_networks())


def get_client_ip(request: Request) -> str:
    """SEC-03: the identity the rate limiter keys on.

    A caller-supplied header is never an identity on its own. `CF-Connecting-IP`
    and `X-Forwarded-For` are only honoured when the direct socket peer is a
    trusted proxy (an address or CIDR in `TRUSTED_PROXIES`); otherwise the
    socket peer is the identity. The previous version preferred those headers
    from anyone, so a caller could rotate `CF-Connecting-IP` on every request
    and receive a fresh quota each time (the limiter measured nothing).

    When the peer *is* trusted, the X-Forwarded-For chain is walked from the
    right, stopping at the first address that is not another trusted proxy —
    that is the client the outermost trusted hop actually saw. `CF-Connecting-IP`
    is only consulted if it parses, and still only from a trusted peer.
    """
    peer = request.client.host if request.client else None
    peer_ip = _parse_ip(peer)

    if not _peer_is_trusted_proxy(peer):
        # No trusted proxy in front of us: the socket peer is the only thing
        # the caller cannot choose.
        return peer_ip or "unknown"

    cf_ip = _parse_ip(request.headers.get("cf-connecting-ip"))
    if cf_ip is not None:
        return cf_ip

    forwarded_for = request.headers.get("x-forwarded-for")
    if forwarded_for:
        for candidate in reversed([part.strip() for part in forwarded_for.split(",") if part.strip()]):
            candidate_ip = _parse_ip(candidate)
            if candidate_ip is None:
                continue
            if _peer_is_trusted_proxy(candidate_ip):
                continue
            return candidate_ip

    return peer_ip or "unknown"


@app.middleware("http")
async def rate_limit_middleware(request: Request, call_next):
    path = request.url.path
    limit = RATE_LIMITS.get(path)
    if request.method == "OPTIONS" or limit is None:
        return await call_next(request)

    client_ip = get_client_ip(request)
    cache_key = f"ratelimit:{client_ip}:{path}"
    remaining = limit - 1
    reset_epoch = int(time.time()) + RATE_LIMIT_WINDOW_SECONDS
    base_headers = {
        "X-RateLimit-Limit": str(limit),
        "X-RateLimit-Remaining": str(remaining),
        "X-RateLimit-Reset": str(reset_epoch),
    }

    try:
        redis_client = await get_redis_client()
        current = await redis_client.incr(cache_key)
        if current == 1:
            await redis_client.expire(cache_key, RATE_LIMIT_WINDOW_SECONDS)
        base_headers["X-RateLimit-Remaining"] = str(max(0, limit - current))
        if current > limit:
            headers = dict(base_headers)
            headers.update(get_cors_headers(request))
            logger.warning("Rate limit breached for %s on %s (%d/%d)", client_ip, path, current, limit)
            return _error_response(
                request, 429, "RATE_LIMIT_EXCEEDED", "Too many requests. Please slow down.", headers
            )
    except Exception:
        # Fail open: rate limiting is a protection layer, never an availability risk.
        logger.warning("Rate limiter unavailable; failing open for %s on %s", client_ip, path, exc_info=True)

    response = await call_next(request)
    for header, value in base_headers.items():
        response.headers.setdefault(header, value)
    return response
