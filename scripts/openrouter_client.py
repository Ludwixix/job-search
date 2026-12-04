#!/usr/bin/env python3
"""Minimal OpenRouter client with task-aware model routing and privacy controls.

Pure stdlib (urllib). Reads the API key from (first match wins):
  1. env OPENROUTER_API_KEY
  2. data/.openrouter_key  (gitignored)
  3. ~/.config/openrouter/api_key

Model choice: fetch the public /models catalogue, filter to models that
support JSON output and have a sane context window, then rank by blended
cost per 1M tokens (prompt + completion) and pick the cheapest that is
still capable. Override with OPENROUTER_MODEL or --model.

Task routing: chat(task=...) resolves a tier (cheap/mid/top) from
memory/model_routing.json and sends the tier list as OpenRouter's `models`
fallback array. Personal-data tasks may never use the cheap tier. Calls
without `task=` keep the cheapest-capable path and the old payload shape
(plus the additive `provider` block).
"""
from __future__ import annotations

import json
import logging
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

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

# Task routing config + one-line-per-call telemetry. Both live under memory/
# so they travel with the repo but never contain prompt or completion text.
ROUTING_FILE = ROOT / "memory" / "model_routing.json"
MODEL_LOG = ROOT / "memory" / "model_log.jsonl"
_ESCALATION_ORDER = ("cheap", "mid", "top")
# Names that reliably signal a small/distilled model even when the id carries
# no parameter count. "flash" and "air" were removed: the current catalogue
# uses them for full-size frontier models (deepseek-v4.1-flash, glm-5.3-flash,
# qwen3.8-flash), so the substring blocked a whole quality band. This set is
# consulted ONLY by pick_model() - the no-task fallback picker. Task routing
# never uses it; tiers are explicit ids.
_SMALL_SUBSTR = ("mini", "micro", "nano", "tiny", "small", "lightning",
                 "lite", "turbo", "instant", "haiku", "8b", "7b", "4b", "3b")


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
    """Total parameter count in billions, best effort, from the model id."""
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


def _active_params_b(model: dict) -> float:
    """Active parameters in billions for MoE ids (`...-30b-a3b`, `...-235b-a22b`).

    Capability tracks total parameters; active parameters only bound compute per
    token. So the quality floor deliberately uses _params_b() (total) and this
    value is recorded for visibility rather than used to admit or reject a
    model - dropping a 120B-A12B MoE because "only" 12B is active per token
    would discard a strong model. Returns 0.0 when the id is dense or unknown.
    """
    import re as _re

    mid = str(model.get("id") or "").lower()
    m = _re.search(r"a(\d+(?:\.\d+)?)b\b", mid)
    if not m:
        return 0.0
    try:
        return float(m.group(1))
    except ValueError:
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


_ROUTING_CACHE: dict[str, tuple[float, dict]] = {}


def load_routing(path: Path | None = None) -> dict:
    """Task -> tier routing config, cached by mtime so edits need no restart."""
    p = Path(os.environ.get("OPENROUTER_ROUTING") or path or ROUTING_FILE)
    try:
        mtime = p.stat().st_mtime
    except OSError as exc:
        raise OpenRouterError(f"routing config missing: {p}") from exc
    hit = _ROUTING_CACHE.get(str(p))
    if hit and hit[0] == mtime:
        return hit[1]
    try:
        cfg = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise OpenRouterError(f"routing config unreadable: {p}: {exc}") from exc
    if not isinstance(cfg.get("tiers"), dict) or not isinstance(cfg.get("tasks"), dict):
        raise OpenRouterError(f"routing config needs 'tiers' and 'tasks': {p}")
    _ROUTING_CACHE[str(p)] = (mtime, cfg)
    return cfg


def route(task: str, *, escalate: int = 0, path: Path | None = None) -> list[str]:
    """Model ids for `task`, default first. Unknown tasks fall back to 'mid'.

    Raises OpenRouterError when a personal-data task resolves to the cheap
    tier, or when a tier has no usable (non-TODO) ids. Both are fail-closed:
    guessing a model for resume text is worse than failing the run.
    """
    cfg = load_routing(path)
    tasks = cfg["tasks"]
    tiers = cfg["tiers"]
    tier = tasks.get(task) or tasks.get("default") or "mid"
    if task not in tasks:
        logging.warning("openrouter: unknown task %r - defaulting to %r", task, tier)
    if tier not in tiers:
        raise OpenRouterError(f"task {task!r} maps to unknown tier {tier!r}")
    if escalate:
        max_steps = int(cfg.get("max_escalations") or 0)
        steps = max(0, min(int(escalate), max_steps))
        idx = (_ESCALATION_ORDER.index(tier) if tier in _ESCALATION_ORDER
               else len(_ESCALATION_ORDER) - 1)
        tier = _ESCALATION_ORDER[min(idx + steps, len(_ESCALATION_ORDER) - 1)]
    if task in (cfg.get("pii_tasks") or []) and tier == "cheap":
        raise OpenRouterError(
            f"refusing: personal-data task {task!r} is routed to the cheap tier "
            f"(fix 'tasks'/'pii_tasks' in {ROUTING_FILE})"
        )
    models = [str(m) for m in (tiers.get(tier) or []) if m and not str(m).startswith("TODO")]
    if not models:
        raise OpenRouterError(f"no usable model ids for tier {tier!r} in {ROUTING_FILE}")
    return models


def _provider_prefs(*, json_mode: bool = False, path: Path | None = None) -> dict:
    """Provider preferences sent with every request.

    Field names verified against openrouter.ai/docs/features/provider-routing
    (2026-12-04): data_collection ("allow" | "deny"), only, allow_fallbacks,
    require_parameters, zdr. `zdr` is opt-in via OPENROUTER_ZDR=1 because it
    narrows the provider set to ZDR endpoints only.
    """
    try:
        cfg = load_routing(path)
    except OpenRouterError:
        cfg = {}
    prefs: dict[str, Any] = {"data_collection": cfg.get("data_collection", "deny")}
    allowed = cfg.get("allowed_providers") or []
    if allowed:
        prefs["only"] = list(allowed)
    if cfg.get("allow_fallbacks") is not None:
        prefs["allow_fallbacks"] = bool(cfg["allow_fallbacks"])
    if json_mode and cfg.get("require_parameters"):
        prefs["require_parameters"] = True
    if os.environ.get("OPENROUTER_ZDR") == "1":
        prefs["zdr"] = True
    return prefs


def _cost_estimate(usage: dict, model_id: str, key: str) -> float | None:
    """USD for this call: the `usage.cost` OpenRouter returns, else pricing x tokens."""
    cost = usage.get("cost")
    if isinstance(cost, (int, float)):
        return float(cost)
    try:
        catalogue = {m.get("id"): m for m in list_models(key)}
    except OpenRouterError:
        return None
    pricing = (catalogue.get(model_id) or {}).get("pricing") or {}
    try:
        pin = float(pricing.get("prompt") or 0)
        pout = float(pricing.get("completion") or 0)
    except (TypeError, ValueError):
        return None
    pt = int(usage.get("prompt_tokens") or 0)
    ct = int(usage.get("completion_tokens") or 0)
    if not (pin or pout) or not (pt or ct):
        return None
    return pt * pin + ct * pout


def _log_call(record: dict) -> None:
    """Append one JSON line to memory/model_log.jsonl.

    Never raises, and never receives prompt or completion text - only ids,
    counts, costs and error class names.
    """
    try:
        MODEL_LOG.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, ensure_ascii=False, sort_keys=True)
        with MODEL_LOG.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except (OSError, TypeError, ValueError):
        logging.warning("openrouter: could not append to %s", MODEL_LOG)


def _max_escalations() -> int:
    try:
        return int(load_routing().get("max_escalations") or 0)
    except OpenRouterError:
        return 0


def chat(
    messages: list[dict],
    *,
    model: str | None = None,
    task: str | None = None,
    key: str = "",
    temperature: float = 0.3,
    max_tokens: int = 4000,
    json_mode: bool = False,
    reasoning_effort: str | None = None,
    timeout: int = 120,
    retries: int = 2,
    verify: Callable[[dict], bool] | None = None,
    escalate: int = 0,
) -> dict:
    """Call /chat/completions. Returns {text, model, usage, cost_estimate}.

    task: resolve a tier from memory/model_routing.json. The tier list is sent
    as OpenRouter's `models` fallback array; an explicit `model` (or
    OPENROUTER_MODEL) still wins for the primary. Without `task`, model
    selection is unchanged.

    verify: optional callable receiving the result dict. False or an exception
    means "failed verification" and escalates one tier, at most
    `max_escalations` times.
    """
    key = key or load_api_key()
    if not key:
        raise OpenRouterError("no OpenRouter API key (set OPENROUTER_API_KEY or data/.openrouter_key)")
    tier_models: list[str] = []
    if task:
        tier_models = route(task, escalate=escalate)
        env_model = (os.environ.get("OPENROUTER_MODEL") or "").strip()
        model = model or env_model or tier_models[0]
        if model not in tier_models:
            tier_models = [model] + [m for m in tier_models if m != model]
    else:
        model = model or pick_model(key)["id"]

    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "provider": _provider_prefs(json_mode=json_mode),
    }
    if task and tier_models:
        # OpenRouter tries `model` first, then these in order (max 3: the
        # documented length cap is unverified, so stay conservative).
        payload["models"] = tier_models[:3]
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    if reasoning_effort:
        # Reasoning models otherwise spend most of max_tokens thinking and
        # truncate the actual answer mid-sentence.
        payload["reasoning"] = {"effort": reasoning_effort}
    escalated = int(escalate)
    while True:
        started = time.monotonic()
        try:
            out = _post_chat(payload, key=key, model=model, timeout=timeout, retries=retries)
        except OpenRouterError as exc:
            _log_call({
                "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "task": task,
                "model_requested": model,
                "model_used": None,
                "escalated": escalated,
                "ok": False,
                "prompt_tokens": None,
                "completion_tokens": None,
                "cost_estimate": None,
                "latency_ms": int((time.monotonic() - started) * 1000),
                "error": type(exc).__name__,
            })
            raise
        usage = out.get("usage") or {}
        cost = _cost_estimate(usage, out.get("model") or model, key)
        passed = True
        if verify is not None:
            try:
                passed = bool(verify(out))
            except Exception:  # noqa: BLE001 - a broken verifier is a failed check
                passed = False
        _log_call({
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "task": task,
            "model_requested": model,
            "model_used": out.get("model"),
            "escalated": escalated,
            "ok": passed,
            "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"),
            "cost_estimate": cost,
            "active_params_b": _active_params_b({"id": out.get("model") or model}),
            "latency_ms": int((time.monotonic() - started) * 1000),
        })
        if passed:
            out["cost_estimate"] = cost
            return out
        if not task or escalated >= _max_escalations():
            raise OpenRouterError(
                f"verification failed for task {task!r} after {escalated} escalation(s)"
            )
        escalated += 1
        tier_models = route(task, escalate=escalated)
        model = tier_models[0]
        payload["model"] = model
        payload["models"] = tier_models[:3]


def _post_chat(payload: dict, *, key: str, model: str, timeout: int, retries: int) -> dict:
    """One logical request with the existing retry/429 behaviour.

    Split out so an escalation can re-issue a whole request and so tests can
    patch a single seam without touching the network.
    """
    body = json.dumps(payload).encode("utf-8")
    last_err = ""
    tried: set[str] = set()
    routed = "models" in payload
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
                # A blank completion is usually a provider hiccup, not a hard
                # error: retry like a 5xx before giving up.
                last_err = "empty completion"
                if attempt < retries:
                    time.sleep(2 * (attempt + 1))
                    continue
                raise OpenRouterError(last_err)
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
                # The provider for this model is rate-limited. Rotating beats
                # sleeping on the same saturated provider - but a routed call
                # must stay inside its tier, because falling back to
                # pick_model() could hand personal data to an unvetted model.
                tried.add(model)
                alt = ""
                if routed:
                    remaining = [m for m in (payload.get("models") or []) if m not in tried]
                    alt = remaining[0] if remaining else ""
                else:
                    try:
                        alt = pick_model(key, exclude=tried)["id"]
                    except OpenRouterError:
                        alt = ""
                # `attempt < retries + 4` was always true inside
                # range(retries + 1); the real bound is the rotation budget.
                if alt and len(tried) <= retries + 1:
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
