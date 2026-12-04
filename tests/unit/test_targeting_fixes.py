"""Targeting/channel classification + Gmail CLI resolution regression tests."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import build_dashboard  # noqa: E402
import gmail_scan  # noqa: E402


def test_aggregator_channels_are_not_direct_tier():
    # LinkedIn/Adzuna/Indeed/Jora alerts must NOT masquerade as direct portals.
    for ch in ("linkedin", "linkedin_alert", "adzuna", "jora", "jora_alert",
               "indeed", "indeed_alert", "seek_alert", "glassdoor"):
        assert build_dashboard.infer_channel(
            {"channel_type": ch, "apply_url": "https://example.com/job/1"}
        ) == "seek_direct", ch


def test_true_direct_and_seek_classification():
    assert build_dashboard.infer_channel(
        {"channel_type": "direct", "apply_url": "https://acme.com/careers/1"}
    ) == "direct"
    assert build_dashboard.infer_channel(
        {"channel_type": "ethicaljobs", "apply_url": "https://www.ethicaljobs.com.au/members/x"}
    ) == "direct"
    assert build_dashboard.infer_channel(
        {"apply_url": "https://www.seek.com.au/job/123"}
    ) == "seek_direct"
    assert build_dashboard.infer_channel(
        {"apply_url": "https://www.seek.com.au/jobs?keywords=it"}
    ) == "seek_search"


def test_resolve_gmail_env_override(tmp_path, monkeypatch):
    fake = tmp_path / "gmail"
    fake.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("GCLI_BIN", str(fake))
    assert gmail_scan.resolve_gmail() == str(fake)


def test_resolve_gmail_default_is_a_gmail_path(monkeypatch):
    monkeypatch.delenv("GCLI_BIN", raising=False)
    resolved = gmail_scan.resolve_gmail()
    assert isinstance(resolved, str) and resolved.endswith("gmail")
