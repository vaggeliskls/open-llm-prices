"""OpenRouter prices from its public models API (no key needed).

OpenRouter resells other providers' models; the price listed is what OpenRouter charges."""

from __future__ import annotations

import json

from ..model import CollectResult, Observation, OfferKey, canonical_claude, slugify
from .base import get, http_client

PROVIDER = "openrouter"
SOURCE_URL = "https://openrouter.ai/models"
API_URL = "https://openrouter.ai/api/v1/models"

FIELDS = {
    "prompt": "input",
    "completion": "output",
    "input_cache_read": "cache_read",
    "input_cache_write": "cache_write",
    "input_cache_write_1h": "cache_write_long",
}
VENDORS = {"x-ai": "xai", "meta-llama": "meta", "mistralai": "mistral"}


def _per_million(value) -> float | None:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return round(v * 1_000_000, 6) if v >= 0 else None  # negative = "varies" (router models)


def parse(payload: dict) -> tuple[list[Observation], list[str]]:
    observations: list[Observation] = []
    for m in payload.get("data", []):
        model_id, pricing = m.get("id") or "", m.get("pricing") or {}
        if "/" not in model_id or ":" in model_id:
            continue  # ":free" and other variants are the same model with special terms
        prices = {f: v for k, f in FIELDS.items() if k in pricing and (v := _per_million(pricing[k])) is not None}
        if "input" not in prices or "output" not in prices or (prices["input"] == 0 and prices["output"] == 0):
            continue
        maker, _, bare = model_id.partition("/")
        name = (m.get("name") or bare).split(": ", 1)[-1]
        observations.append(Observation(
            provider=PROVIDER, model=slugify(model_id), name=name, vendor=VENDORS.get(maker, maker),
            family=canonical_claude(slugify(bare)), key=OfferKey(), prices=prices,
            source_url=f"https://openrouter.ai/{model_id}",
        ))
    if len(observations) < 20:
        raise RuntimeError("openrouter: models API returned too few priced models; format changed?")
    return observations, []


def collect() -> CollectResult:
    with http_client() as client:
        text = get(client, API_URL).text
    payload = json.loads(text)
    observations, warnings = parse(payload)
    # Keep only what was read, so the stored evidence stays small.
    evidence = [{"id": m.get("id"), "name": m.get("name"), "pricing": m.get("pricing")} for m in payload.get("data", [])]
    return CollectResult(PROVIDER, observations, json.dumps(evidence, sort_keys=True).encode(), "json", warnings)
