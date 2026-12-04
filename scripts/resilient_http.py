"""Polite HTTP fetching: retries, Retry-After, and per-domain cooldowns.

Scrapers used to hammer a domain after a 429/503 and treat 403 as transient. This
module adds back-off that the site can actually see: honour `Retry-After`, cool a
whole domain down after a block, and never retry a definitive 404/410.

Deliberately **not** ported from the reference project: rotating browser
fingerprints, proxy hopping or any other anti-bot evasion. A block means stop.
"""
from __future__ import annotations

import email.utils
import random
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import urlparse

USER_AGENT = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
              "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36")

BLOCK_COOLDOWN_S = 300      # 403/401: stop touching the domain for 5 minutes
RATE_COOLDOWN_S = 60        # 429 without Retry-After


@dataclass
class FetchResult:
    status: int | None
    text: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    error: str = ""
    attempts: int = 0
    cooled_down: bool = False

    @property
    def ok(self) -> bool:
        return self.status is not None and 200 <= self.status < 300


class DomainCooldown:
    """Thread-safe, in-memory per-domain cooldown tracker."""

    def __init__(self) -> None:
        self._until: dict[str, float] = {}
        self._lock = threading.Lock()

    def blocked_for(self, host: str, *, now: float | None = None) -> float:
        now = time.monotonic() if now is None else now
        with self._lock:
            remaining = self._until.get(host, 0.0) - now
        return max(0.0, remaining)

    def penalise(self, host: str, seconds: float, *, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        with self._lock:
            self._until[host] = max(self._until.get(host, 0.0), now + max(0.0, seconds))

    def clear(self, host: str | None = None) -> None:
        with self._lock:
            if host is None:
                self._until.clear()
            else:
                self._until.pop(host, None)


COOLDOWN = DomainCooldown()


def _host(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""


def parse_retry_after(value: str | None) -> float | None:
    """Seconds from a Retry-After header (numeric or HTTP-date)."""
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    try:
        when = email.utils.parsedate_to_datetime(raw)
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError):
        return None


def _default_request(url: str, timeout: int) -> tuple[int, dict[str, str], str]:
    req = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "text/html", "Accept-Language": "en-AU,en;q=0.9"}
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read(500_000).decode("utf-8", "ignore")
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, body
    except urllib.error.HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in (exc.headers or {}).items()}, ""


def fetch(
    url: str,
    *,
    timeout: int = 15,
    retries: int = 2,
    backoff: float = 1.5,
    jitter: float = 0.25,
    request_fn=_default_request,
    sleep=time.sleep,
    random_fn=random.random,
    cooldown: DomainCooldown | None = None,
) -> FetchResult:
    """Fetch a URL politely. Never raises; returns a FetchResult."""
    tracker = cooldown or COOLDOWN
    host = _host(url)
    remaining = tracker.blocked_for(host)
    if remaining > 0:
        return FetchResult(None, error=f"domain cooling down ({remaining:.0f}s left)", cooled_down=True)

    result = FetchResult(status=None)
    for attempt in range(retries + 1):
        result.attempts = attempt + 1
        try:
            status, headers, text = request_fn(url, timeout)
        except Exception as exc:  # noqa: BLE001 - timeout/DNS/TLS
            result.error = str(exc)[:200]
            if attempt >= retries:
                return result
            sleep(backoff * (2 ** attempt) + jitter * random_fn())
            continue

        result.status, result.text, result.headers = status, text, headers or {}

        if 200 <= status < 300:
            result.error = ""
            return result
        if status in (404, 410):
            result.error = f"HTTP {status}"
            return result
        if status in (401, 403):
            tracker.penalise(host, BLOCK_COOLDOWN_S)
            result.error = f"HTTP {status} (domain cooled down {BLOCK_COOLDOWN_S}s)"
            result.cooled_down = True
            return result
        if status == 429:
            wait = parse_retry_after(result.headers.get("retry-after")) or RATE_COOLDOWN_S
            tracker.penalise(host, wait)
            result.error = f"HTTP 429 (cooling down {wait:.0f}s)"
            result.cooled_down = True
            return result
        if status >= 500:
            result.error = f"HTTP {status}"
            if attempt >= retries:
                return result
            sleep(backoff * (2 ** attempt) + jitter * random_fn())
            continue
        result.error = f"HTTP {status}"
        return result
    return result
