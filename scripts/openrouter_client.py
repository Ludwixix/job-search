#!/usr/bin/env python3
"""Minimal OpenRouter client with cheapest-capable model selection.

Pure stdlib (urllib). Reads the API key from (first match wins):
  1. env OPENROUTER_API_KEY
  2. data/.openrouter_key  (gitignored)
  3. ~/.config/openrouter/api_key

Model choice: fetch the public /models catalogue, filter to models that
support JSON output and have a sane context window, then rank by blended
cost per 1M tokens (prompt + completion) and pick the cheapest that is
still capable. Override with OPENROUTER_MODEL or --model.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
API_BASE = "https://openrouter.ai/api/v1"
KEY_FILE = ROOT / "data" / ".openrouter_key"
USER_KEY_FILE = Path.home() / ".config" / "openrouter" / "api_key"

# Models known to be weak at structured long-form writing; never auto-pick.
_DENY_SUBSTR = ("free", ":online", "vision", "embed", "guard", "moderation", ":batch",
                "mistral-small", "mistral-nemo", "gpt-oss-20b")
MIN_CONTEXT = 32_000
# A resume + cover letter is ~6k output tokens of careful prose. Tiny models
# drift, invent metrics and break the ATS structure, so a cheap model is only
# "affordable" if it can actually do the job.
MIN_PARAMS_B = 20.0
# Quality floor: Sam pays ~5-10c per generated resume set. Cheapest-capable
# alone picks mistral-small (~2c) which under-writes and fabricates; anything
# past ~10c/resume is overpaying for this task. Set via BESPOKE_MAX_COST.
MAX_COST_PER_1M = float(os.environ.get("BESPOKE_MAX_COST") or 1.00)  # USD blended /1M tokens
# Names that reliably signal a small/distilled model even when the id carries
# no parameter count (solar-mini, nova-micro, *-flash, *-lightning, ...).
_SMALL_SUBSTR = ("mini", "micro", "nano", "tiny", "small", "flash", "lightning",
                 "lite", "air", "turbo", "instant", "haiku", "8b", "7b", "4b", "3b")


class OpenRouterError(RuntimeError):
    pass


def load_api_key() -> str:
    key = (os.environ.get("OPENROUTER_API_KEY") or "").strip()
    if key:
        return key
    for p in (KEY_FILE, USER_KEY_FILE):
        try:
            if p.exists():
                v = p.read_text(encoding="utf-8").strip()
                if v:
                    return v
        except OSError:
            continue
    return ""


def _get(url: str, key: str = "", timeout: int = 30) -> Any:
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}"} if key else {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _price(model: dict) -> float:
    """Blended USD per 1M tokens (OpenRouter prices are per single token)."""
    p = model.get("pricing") or {}
    try:
        prompt = float(p.get("prompt") or 0)
        completion = float(p.get("completion") or 0)
    except (TypeError, ValueError):
        return float("inf")
    # blended: assume ~3:1 prompt:completion for this workload
    return (prompt * 0.75 + completion * 0.25) * 1_000_000


# Known sizes for ids that carry no parameter count. Only used to apply the
# quality floor; an unknown id is treated as "large enough".
_KNOWN_SIZE_B = {
    "mistral-nemo": 12.0,
    "mistral-small": 24.0,
    "mistral-medium": 123.0,
    "gpt-oss-20b": 20.0,
    "gpt-oss-120b": 120.0,
    "llama-3.1-8b": 8.0,
    "llama-3.3-70b": 70.0,
    "nova-micro": 3.0,
    "nova-lite": 12.0,
    "nova-pro": 40.0,
}


def _params_b(model: dict) -> float:
    """Best-effort parameter count in billions from the model id."""
    import re as _re

    mid = str(model.get("id") or "").lower()
    m = _re.search(r"(\d+(?:\.\d+)?)\s*b\b", mid)
    if m:
        try:
            return float(m.group(1))
        except ValueError:
            pass
    for key, size in _KNOWN_SIZE_B.items():
        if key in mid:
            return size
    return 0.0


_MODELS_CACHE: dict[str, tuple[float, list[dict]]] = {}
_MODELS_TTL = 300.0  # seconds


def list_models(key: str = "") -> list[dict]:
    """Model catalogue with a 5-minute cache. pick_model() is called on every
    LLM pass and again on each 429 rotation; without the cache that is one
    HTTP round-trip per pass for data that barely changes."""
    import time as _time
    now = _time.monotonic()
    hit = _MODELS_CACHE.get(key)
    if hit and now - hit[0] < _MODELS_TTL:
        return hit[1]
    try:
        data = _get(f"{API_BASE}/models", key)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise OpenRouterError(f"could not fetch model catalogue: {exc}") from exc
    models = data.get("data") or []
    _MODELS_CACHE[key] = (now, models)
    return models


def pick_model(key: str = "", *, min_context: int = MIN_CONTEXT,
               exclude: set[str] | None = None) -> dict:
    """Return the cheapest model that meets the capability floor.

    exclude: model ids to skip (e.g. ones that just returned 429). Falls back
    to progressively pricier candidates instead of retrying a dead provider.
    """
    exclude = exclude or set()
    override = (os.environ.get("OPENROUTER_MODEL") or "").strip()
    models = list_models(key)
    if not models:
        raise OpenRouterError("empty model catalogue")
    if override:
        for m in models:
            if m.get("id") == override:
                return m
        return {"id": override, "pricing": {}}
    candidates = []
    for m in models:
        mid = str(m.get("id") or "")
        if not mid or mid in exclude:
            continue
        if any(s in mid.lower() for s in _DENY_SUBSTR):
            continue
        ctx = m.get("context_length") or 0
        if ctx and ctx < min_context:
            continue
        # Capability gate: we need reliable JSON output and normal sampling
        # knobs. This is the real signal — far better than guessing from names.
        params = set(m.get("supported_parameters") or [])
        if not {"response_format", "temperature"} <= params:
            continue
        # Text-in / text-out only; skip vision, audio and file-extraction models.
        arch = m.get("architecture") or {}
        if arch.get("input_modalities") and arch["input_modalities"] != ["text"]:
            continue
        price = _price(m)
        if price == float("inf") or price <= 0:
            continue
        # Quality ceiling: skip bargain-bin models that fail on structured
        # long-form prose. price is blended $/1M; the ceiling keeps us in the
        # ~5-10c-per-resume band Sam approved.
        if price > MAX_COST_PER_1M:
            continue
        # Only apply the size floor when the id actually states a size; many
        # frontier models do not, and we must not exclude them.
        size = _params_b(m)
        if size and size < MIN_PARAMS_B:
            continue
        if not size and any(t in mid.lower() for t in _SMALL_SUBSTR):
            continue
        candidates.append((price, mid, m))
    if not candidates:
        raise OpenRouterError("no priced model met the capability floor")
    candidates.sort(key=lambda t: (t[0], t[1]))
    return candidates[0][2]


def chat(
    messages: list[dict],
    *,
    model: str | None = None,
    key: str = "",
    temperature: float = 0.3,
    max_tokens: int = 4000,
    json_mode: bool = False,
    reasoning_effort: str | None = None,
    timeout: int = 120,
    retries: int = 2,
) -> dict:
    """Call /chat/completions. Returns {text, model, usage, cost_estimate}."""
    key = key or load_api_key()
    if not key:
        raise OpenRouterError("no OpenRouter API key (set OPENROUTER_API_KEY or data/.openrouter_key)")
    model = model or pick_model(key)["id"]
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    if reasoning_effort:
        # Reasoning models otherwise spend most of max_tokens thinking and
        # truncate the actual answer mid-sentence.
        payload["reasoning"] = {"effort": reasoning_effort}
    body = json.dumps(payload).encode("utf-8")
    last_err = ""
    tried: set[str] = set()
    for attempt in range(retries + 1):
        req = urllib.request.Request(
            f"{API_BASE}/chat/completions",
            data=body,
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
                "HTTP-Referer": "https://github.com/Ludwixix/job-search",
                "X-Title": "Sam Job Command Center",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.loads(r.read().decode("utf-8"))
            choice = (data.get("choices") or [{}])[0]
            text = ((choice.get("message") or {}).get("content") or "").strip()
            if not text:
                raise OpenRouterError("empty completion")
            return {
                "text": text,
                "model": data.get("model") or model,
                "usage": data.get("usage") or {},
            }
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8")[:400]
            except Exception:
                pass
            last_err = f"HTTP {exc.code}: {detail}"
            if exc.code == 429:
                # The provider for this model is rate-limited. Rotating to the
                # next-cheapest capable model beats sleeping and retrying the
                # same saturated provider.
                tried.add(model)
                try:
                    alt = pick_model(key, exclude=tried)["id"]
                except OpenRouterError:
                    alt = ""
                if alt and attempt < retries + 4:
                    payload["model"] = alt
                    model = alt
                    body = json.dumps(payload).encode("utf-8")
                    time.sleep(1)
                    continue
            if exc.code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(2 * (attempt + 1))
                continue
            raise OpenRouterError(last_err) from exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            last_err = str(exc)
            if attempt < retries:
                time.sleep(2 * (attempt + 1))
                continue
            raise OpenRouterError(last_err) from exc
    raise OpenRouterError(last_err or "unknown error")


def main() -> int:
    import argparse

    ap = argparse.ArgumentParser(description="OpenRouter client helper")
    ap.add_argument("--list-models", action="store_true")
    ap.add_argument("--pick", action="store_true", help="show the auto-selected model")
    ap.add_argument("--prompt", help="send a one-off prompt")
    args = ap.parse_args()
    key = load_api_key()
    if not key:
        print("no API key found (OPENROUTER_API_KEY, data/.openrouter_key, or ~/.config/openrouter/api_key)")
        return 1
    if args.list_models:
        for m in sorted(list_models(key), key=_price)[:25]:
            print(f"${_price(m):>8.3f}/M  {m.get('id')}")
        return 0
    if args.pick:
        m = pick_model(key)
        print(json.dumps({"id": m.get("id"), "blended_price_per_1m": _price(m), "context": m.get("context_length")}, indent=2))
        return 0
    if args.prompt:
        print(chat([{"role": "user", "content": args.prompt}])["text"])
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
