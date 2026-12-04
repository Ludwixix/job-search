"""Tests for polite fetching: retries, Retry-After, domain cooldowns."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import resilient_http  # noqa: E402

URL = "https://www.seek.com.au/job/123"


def _seq(replies):
    """request_fn that returns queued (status, headers, text) then repeats the last."""
    queue = list(replies)

    def fn(url, timeout):
        return queue.pop(0) if len(queue) > 1 else queue[0]

    return fn


def test_success_returns_text_without_sleep():
    slept = []
    res = resilient_http.fetch(
        URL, request_fn=_seq([(200, {}, "<html>ok</html>")]),
        sleep=slept.append, cooldown=resilient_http.DomainCooldown(),
    )
    assert res.ok and res.text == "<html>ok</html>"
    assert res.attempts == 1 and slept == []


def test_404_is_not_retried():
    res = resilient_http.fetch(
        URL, request_fn=_seq([(404, {}, "")]),
        sleep=lambda _s: None, cooldown=resilient_http.DomainCooldown(),
    )
    assert res.status == 404 and res.attempts == 1


def test_429_honours_retry_after_and_sets_cooldown():
    tracker = resilient_http.DomainCooldown()
    slept = []
    res = resilient_http.fetch(
        URL,
        request_fn=_seq([(429, {"retry-after": "30"}, "")]),
        sleep=slept.append, cooldown=tracker,
    )
    assert res.status == 429 and res.cooled_down
    assert slept == []                       # we do not spin during the wait
    assert tracker.blocked_for("www.seek.com.au") > 20


def test_blocked_domain_short_circuits_without_request():
    tracker = resilient_http.DomainCooldown()
    tracker.penalise("www.seek.com.au", 120)
    called = []
    res = resilient_http.fetch(
        URL, request_fn=lambda u, t: called.append(u) or (200, {}, "x"),
        sleep=lambda _s: None, cooldown=tracker,
    )
    assert res.status is None and res.cooled_down
    assert called == []


def test_403_cools_domain_and_does_not_retry():
    tracker = resilient_http.DomainCooldown()
    res = resilient_http.fetch(
        URL, request_fn=_seq([(403, {}, "")]),
        sleep=lambda _s: None, cooldown=tracker,
    )
    assert res.attempts == 1 and res.cooled_down
    assert tracker.blocked_for("www.seek.com.au") > 200


def test_500_retries_with_backoff_then_succeeds():
    slept = []
    res = resilient_http.fetch(
        URL,
        request_fn=_seq([(500, {}, ""), (502, {}, ""), (200, {}, "ok")]),
        sleep=slept.append, cooldown=resilient_http.DomainCooldown(), retries=2,
    )
    assert res.ok and res.attempts == 3
    assert len(slept) == 2 and slept[1] > slept[0]   # exponential-ish


def test_transport_errors_are_reported_not_raised():
    def boom(url, timeout):
        raise TimeoutError("timed out")

    res = resilient_http.fetch(URL, request_fn=boom, sleep=lambda _s: None,
                               cooldown=resilient_http.DomainCooldown(), retries=1)
    assert res.status is None and "timed out" in res.error


def test_parse_retry_after_variants():
    assert resilient_http.parse_retry_after("45") == 45
    assert resilient_http.parse_retry_after("") is None
    assert resilient_http.parse_retry_after("not-a-date") is None
    future = "Wed, 21 Oct 2037 07:28:00 GMT"
    assert (resilient_http.parse_retry_after(future) or 0) > 0
