"""Allowlisted HTTP metadata for a single provider attempt."""

import re
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from uuid import uuid4

import httpx

_LIMIT_HEADERS = (
    "retry-after", "x-ratelimit-limit-requests", "x-ratelimit-limit-tokens",
    "x-ratelimit-remaining-requests", "x-ratelimit-remaining-tokens",
    "x-ratelimit-reset-requests", "x-ratelimit-reset-tokens",
)
_DURATION = re.compile(r"(?:(\d{1,6})h)?(?:(\d{1,6})m)?(?:(\d{1,6}(?:\.\d{1,6})?)s)?")
_HTTP_DATE = re.compile(r"[A-Z][a-z]{2}, \d{2} [A-Z][a-z]{2} \d{4} \d{2}:\d{2}:\d{2} GMT")


def safe_limit_headers(headers: httpx.Headers) -> dict[str, str]:
    """Keep recognized limit headers with numeric, duration, or HTTP-date values."""
    safe = {}
    for name in _LIMIT_HEADERS:
        value = headers.get(name, "").strip()
        if not value or len(value) > 40:
            continue
        if re.fullmatch(r"[0-9]{1,12}", value) or (
            "reset" in name and _DURATION.fullmatch(value)
        ) or (name == "retry-after" and _HTTP_DATE.fullmatch(value)):
            safe[name] = value
    return safe


def cooldown_seconds(headers: dict[str, str]) -> float:
    """Infer a cooldown from explicit retry guidance or exhausted counters."""
    delays = [1.0]
    retry_after = headers.get("retry-after")
    if retry_after:
        if retry_after.isdecimal():
            delays.append(float(retry_after))
        else:
            try:
                delays.append((parsedate_to_datetime(retry_after) - datetime.now(timezone.utc)).total_seconds())
            except (ValueError, OverflowError):
                pass
    for counter in ("requests", "tokens"):
        if headers.get(f"x-ratelimit-remaining-{counter}") != "0":
            continue
        reset = headers.get(f"x-ratelimit-reset-{counter}", "")
        if match := _DURATION.fullmatch(reset):
            hours, minutes, seconds = (float(part or 0) for part in match.groups())
            delays.append(hours * 3600 + minutes * 60 + seconds)
        elif reset.isdecimal():
            value = float(reset)
            delays.append(value - datetime.now(timezone.utc).timestamp() if value >= 1e9 else value)
    return max(delays)


@dataclass
class RequestTelemetry:
    """Safe HTTP diagnostics for an adapter invocation."""

    attempt_id: str = field(default_factory=lambda: uuid4().hex)
    http_status: int | None = None
    rate_limits: dict[str, str] = field(default_factory=dict)
    dispatched: bool = False
    blocked: bool = False
    latency_ms: float | None = None
    rate_limit_cause: str | None = None
    cooldown_seconds: float | None = None
    routing: str = "primary"
    response_format: str | None = None
    provider_error_code: str | None = None
    provider_error_type: str | None = None
    provider_error_category: str | None = None
    failed_generation_present: bool | None = None
    provider_request_id: str | None = None


current_request: ContextVar[RequestTelemetry | None] = ContextVar("provider_request", default=None)
current_routing: ContextVar[str] = ContextVar("provider_routing", default="primary")


class ObservedTransport(httpx.BaseTransport):
    """Capture safe metadata without accessing request headers or response bodies."""

    def __init__(self, upstream: httpx.BaseTransport) -> None:
        self._upstream = upstream

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        """Observe an outbound request and its HTTP response, if available."""
        attempt = current_request.get()
        if attempt is not None:
            attempt.dispatched = True
        response = self._upstream.handle_request(request)
        if attempt is not None:
            attempt.http_status = response.status_code
            attempt.rate_limits = safe_limit_headers(response.headers)
            request_id = response.headers.get("x-request-id", "")
            if re.fullmatch(r"req_[a-zA-Z0-9]{8,64}", request_id):
                attempt.provider_request_id = request_id
        return response

    def close(self) -> None:
        """Close the wrapped transport."""
        self._upstream.close()
