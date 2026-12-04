"""Tests for task-aware model routing, privacy controls and the request fixes.

No network: urllib.request.urlopen is replaced with a fake that serves a
fixture catalogue for GET /models and queued responses for POST
/chat/completions. No real API key is read, logged or printed.
"""
from __future__ import annotations

import io
import json
import sys
import urllib.error
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import openrouter_client as orc  # noqa: E402

KEY = "test-key-not-real"

CFG = {
    "tiers": {"cheap": ["c1", "c2"], "mid": ["m1"], "top": ["t1", "t2"]},
    "tasks": {
        "job_ad_extract": "cheap",
        "recruiter_review": "mid",
        "resume_cover_letter": "top",
        "default": "mid",
    },
    "pii_tasks": ["resume_cover_letter", "recruiter_review"],
    "allowed_providers": [],
    "data_collection": "deny",
    "require_parameters": True,
    "max_escalations": 1,
}


def _model(mid, ctx=200_000, prompt="0.0000002", completion="0.000001"):
    return {
        "id": mid,
        "context_length": ctx,
        "pricing": {"prompt": prompt, "completion": completion},
        "supported_parameters": ["response_format", "temperature"],
        "architecture": {"input_modalities": ["text"]},
    }


CATALOGUE = [_model("vendor/alpha-100b"), _model("vendor/beta-50b")]


class _Resp:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode()

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _completion(text, model="vendor/alpha-100b", cost=0.0012, pt=120, ct=80):
    return _Resp({
        "model": model,
        "choices": [{"message": {"content": text}}],
        "usage": {"prompt_tokens": pt, "completion_tokens": ct,
                  "total_tokens": pt + ct, "cost": cost},
    })


def _http_429():
    return urllib.error.HTTPError(
        "https://openrouter.ai/api/v1/chat/completions", 429, "rate limited", {},
        io.BytesIO(b"slow down"),
    )


class FakeHTTP:
    """urlopen replacement: fixture catalogue + queued chat responses."""

    def __init__(self, responses, catalogue=None):
        self.catalogue = catalogue if catalogue is not None else CATALOGUE
        self.responses = list(responses)
        self.chat_payloads = []

    def __call__(self, req, timeout=None):
        url = getattr(req, "full_url", str(req))
        if url.endswith("/models"):
            return _Resp({"data": self.catalogue})
        self.chat_payloads.append(json.loads(req.data.decode()))
        item = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(item, Exception):
            raise item
        return item


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    """No sleeps, and never reuse a cached catalogue across tests."""
    monkeypatch.setattr(orc.time, "sleep", lambda _s: None)
    monkeypatch.setattr(orc, "_MODELS_CACHE", {})
    monkeypatch.setattr(orc, "_ROUTING_CACHE", {})


@pytest.fixture()
def routing(tmp_path, monkeypatch):
    """Point routing + telemetry at tmp files; nothing real is touched."""
    def _write(cfg):
        p = tmp_path / "model_routing.json"
        p.write_text(json.dumps(cfg), encoding="utf-8")
        monkeypatch.setenv("OPENROUTER_ROUTING", str(p))
        monkeypatch.setattr(orc, "MODEL_LOG", tmp_path / "model_log.jsonl")
        monkeypatch.setattr(orc, "_ROUTING_CACHE", {})
        return p
    return _write


# --------------------------------------------------------------------------
# route()
# --------------------------------------------------------------------------

def test_route_returns_the_tier_list_for_each_task(routing):
    routing(CFG)
    assert orc.route("resume_cover_letter") == ["t1", "t2"]
    assert orc.route("job_ad_extract") == ["c1", "c2"]
    assert orc.route("recruiter_review") == ["m1"]


def test_unknown_task_defaults_to_mid_with_a_warning(routing, caplog):
    routing(CFG)
    with caplog.at_level("WARNING"):
        assert orc.route("brand_new_task") == ["m1"]
    assert any("unknown task" in rec.getMessage() for rec in caplog.records)


def test_pii_task_routed_to_cheap_tier_raises(routing):
    cfg = json.loads(json.dumps(CFG))
    cfg["tasks"]["resume_cover_letter"] = "cheap"
    routing(cfg)
    with pytest.raises(orc.OpenRouterError, match="personal-data"):
        orc.route("resume_cover_letter")


def test_cheap_pii_chat_fails_before_any_request(routing, monkeypatch):
    cfg = json.loads(json.dumps(CFG))
    cfg["tasks"]["resume_cover_letter"] = "cheap"
    routing(cfg)
    fake = FakeHTTP([_completion("should never be used")])
    monkeypatch.setattr(orc.urllib.request, "urlopen", fake)

    with pytest.raises(orc.OpenRouterError, match="personal-data"):
        orc.chat([{"role": "user", "content": "resume text"}],
                 task="resume_cover_letter", key=KEY)
    assert fake.chat_payloads == []


# --------------------------------------------------------------------------
# chat() without task: unchanged selection and payload
# --------------------------------------------------------------------------

def test_chat_without_task_keeps_selection_and_payload(routing, monkeypatch):
    routing(CFG)
    fake = FakeHTTP([_completion("hello")])
    monkeypatch.setattr(orc.urllib.request, "urlopen", fake)

    msgs = [{"role": "user", "content": "hi"}]
    out = orc.chat(msgs, key=KEY, temperature=0.3, max_tokens=4000)
    expected = orc.pick_model(KEY)["id"]

    payload = fake.chat_payloads[0]
    assert payload["model"] == expected
    assert "models" not in payload
    assert payload["messages"] == msgs
    assert payload["temperature"] == 0.3
    assert payload["max_tokens"] == 4000
    assert payload["provider"] == {"data_collection": "deny"}
    assert out["text"] == "hello"
    assert out["cost_estimate"] == 0.0012


def test_chat_without_task_returns_cost_estimate_from_pricing(routing, monkeypatch):
    routing(CFG)
    resp = _completion("ok")
    resp_payload = json.loads(resp.read().decode())
    resp_payload["usage"].pop("cost")          # force the pricing fallback
    fake = FakeHTTP([_Resp(resp_payload)])
    monkeypatch.setattr(orc.urllib.request, "urlopen", fake)

    out = orc.chat([{"role": "user", "content": "hi"}], key=KEY)
    # 120 prompt * 2e-7 + 80 completion * 1e-6
    assert out["cost_estimate"] == pytest.approx(120 * 2e-7 + 80 * 1e-6)


# --------------------------------------------------------------------------
# routed payload: models fallback array + provider preferences
# --------------------------------------------------------------------------

def test_chat_sends_tier_models_and_provider_prefs(routing, monkeypatch):
    cfg = json.loads(json.dumps(CFG))
    cfg["tiers"]["cheap"] = ["c1", "c2", "c3", "c4"]
    routing(cfg)
    fake = FakeHTTP([_completion("ok", model="c1")])
    monkeypatch.setattr(orc.urllib.request, "urlopen", fake)

    orc.chat([{"role": "user", "content": "ad"}],
             task="job_ad_extract", key=KEY, json_mode=True)

    payload = fake.chat_payloads[0]
    assert payload["model"] == "c1"
    assert payload["models"] == ["c1", "c2", "c3"]        # truncated to 3
    assert payload["provider"] == {"data_collection": "deny", "require_parameters": True}
    assert payload["response_format"] == {"type": "json_object"}


def test_explicit_model_is_prepended_to_the_tier_list(routing, monkeypatch):
    routing(CFG)
    fake = FakeHTTP([_completion("ok", model="explicit/model")])
    monkeypatch.setattr(orc.urllib.request, "urlopen", fake)

    orc.chat([{"role": "user", "content": "x"}], model="explicit/model",
             task="resume_cover_letter", key=KEY)

    payload = fake.chat_payloads[0]
    assert payload["model"] == "explicit/model"
    assert payload["models"][0] == "explicit/model"
    assert "t1" in payload["models"]


# --------------------------------------------------------------------------
# escalation
# --------------------------------------------------------------------------

def test_escalation_moves_one_tier_then_stops(routing, monkeypatch):
    routing(CFG)                       # recruiter_review -> mid, max_escalations 1
    fake = FakeHTTP([
        _completion("bad", model="m1"),
        _completion("bad", model="t1"),
        _completion("never", model="t1"),
    ])
    monkeypatch.setattr(orc.urllib.request, "urlopen", fake)

    with pytest.raises(orc.OpenRouterError, match="verification failed"):
        orc.chat([{"role": "user", "content": "x"}], task="recruiter_review",
                 key=KEY, verify=lambda _out: False)

    assert [p["model"] for p in fake.chat_payloads] == ["m1", "t1"]


def test_escalation_returns_the_second_attempt_when_it_passes(routing, monkeypatch):
    routing(CFG)
    fake = FakeHTTP([_completion("bad", model="m1"), _completion("good", model="t1")])
    monkeypatch.setattr(orc.urllib.request, "urlopen", fake)

    seen = []

    def verify(out):
        seen.append(out["model"])
        return out["model"] == "t1"

    out = orc.chat([{"role": "user", "content": "x"}], task="recruiter_review",
                   key=KEY, verify=verify)
    assert out["text"] == "good"
    assert seen == ["m1", "t1"]


# --------------------------------------------------------------------------
# telemetry
# --------------------------------------------------------------------------

def test_model_log_records_counts_without_any_text(routing, monkeypatch, tmp_path):
    routing(CFG)
    fake = FakeHTTP([_completion("COMPLETION-SECRET-XYZ")])
    monkeypatch.setattr(orc.urllib.request, "urlopen", fake)

    orc.chat([{"role": "user", "content": "PROMPT-SECRET-XYZ"}],
             task="job_ad_extract", key=KEY)

    text = (tmp_path / "model_log.jsonl").read_text(encoding="utf-8")
    assert "PROMPT-SECRET-XYZ" not in text
    assert "COMPLETION-SECRET-XYZ" not in text
    assert KEY not in text

    record = json.loads(text.strip().splitlines()[-1])
    assert set(record) == {
        "ts", "task", "model_requested", "model_used", "escalated", "ok",
        "prompt_tokens", "completion_tokens", "cost_estimate",
        "active_params_b", "latency_ms",
    }
    assert record["task"] == "job_ad_extract"
    assert record["ok"] is True
    assert record["prompt_tokens"] == 120
    assert record["completion_tokens"] == 80
    assert record["cost_estimate"] == 0.0012


# --------------------------------------------------------------------------
# request fixes: empty completion retry, 429 rotation
# --------------------------------------------------------------------------

def test_empty_completion_is_retried_before_failing(routing, monkeypatch):
    routing(CFG)
    fake = FakeHTTP([_completion(""), _completion("recovered")])
    monkeypatch.setattr(orc.urllib.request, "urlopen", fake)

    out = orc.chat([{"role": "user", "content": "x"}], model="vendor/alpha-100b",
                   key=KEY, retries=2)
    assert out["text"] == "recovered"
    assert len(fake.chat_payloads) == 2


def test_empty_completion_still_fails_after_the_retry_budget(routing, monkeypatch):
    routing(CFG)
    fake = FakeHTTP([_completion("")])
    monkeypatch.setattr(orc.urllib.request, "urlopen", fake)

    with pytest.raises(orc.OpenRouterError, match="empty completion"):
        orc.chat([{"role": "user", "content": "x"}], model="vendor/alpha-100b",
                 key=KEY, retries=1)
    assert len(fake.chat_payloads) == 2            # first attempt + one retry


def test_429_rotates_to_the_next_capable_model(routing, monkeypatch):
    routing(CFG)
    fake = FakeHTTP([_http_429(), _completion("ok", model="vendor/beta-50b")])
    monkeypatch.setattr(orc.urllib.request, "urlopen", fake)

    out = orc.chat([{"role": "user", "content": "x"}], key=KEY, retries=2)
    assert [p["model"] for p in fake.chat_payloads] == [
        "vendor/alpha-100b", "vendor/beta-50b",
    ]
    assert out["text"] == "ok"


def test_routed_429_rotates_within_the_tier_and_never_to_pick_model(routing, monkeypatch):
    cfg = json.loads(json.dumps(CFG))
    cfg["tiers"]["cheap"] = ["c1", "c2"]
    routing(cfg)
    fake = FakeHTTP([_http_429(), _completion("ok", model="c2")])
    monkeypatch.setattr(orc.urllib.request, "urlopen", fake)

    orc.chat([{"role": "user", "content": "ad"}], task="job_ad_extract",
             key=KEY, retries=2)

    models = [p["model"] for p in fake.chat_payloads]
    assert models == ["c1", "c2"]
    assert "vendor/alpha-100b" not in models        # never leaves the tier
