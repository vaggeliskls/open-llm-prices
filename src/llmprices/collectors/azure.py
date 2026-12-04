"""Azure OpenAI (Foundry Models) prices from the public Azure Retail Prices API.

Azure meter names are terse and inconsistent ("5.6 luna ShortCo Cd Inp Std DZ",
"56luna LoCo CdWr12h Dz", "gpt 4o 1120 cached Inp regnl"), so we decode them
token by token. Anything we cannot decode confidently is reported, never guessed.
v0.1 covers text-token meters of OpenAI models only.
"""

from __future__ import annotations

import json
import re
import urllib.parse
from dataclasses import dataclass
from datetime import date

from ..model import CollectResult, Observation, OfferKey
from .base import get, http_client

PROVIDER = "azure"
API = "https://prices.azure.com/api/retail/prices"
SOURCE_URL = "https://azure.microsoft.com/pricing/details/azure-openai/"
PRODUCTS = {"Azure OpenAI", "Azure OpenAI GPT5", "Azure OpenAI GPT6", "Azure OpenAI Reasoning"}
DEFAULT_REGIONS = ["eastus2", "swedencentral"]

# Non text-token meters (out of scope for v0.1).
EXCLUDE = re.compile(
    r"\b(ft|training|trng|hosting|grader|grdr|aud|audio|img|image|transcribe|tts|video|sora|"
    r"embedding|dev|rft|txt|text|computer|realtime\w*|rtime|rt|research)\b|aud\d|realtime|-rt-",
    re.I,
)

KIND = {"inp": "input", "input": "input", "inpt": "input", "in": "input",
        "opt": "output", "outp": "output", "output": "output", "out": "output", "outpt": "output"}
CACHED = {"cd", "cached", "cchd", "ccchd"}
WRITE = {"wr"}
LONG_TTL = {"12hr", "12h"}
ENDPOINT = {"gl": "global", "glbl": "global", "global": "global", "glb": "global",
            "dz": "datazone", "dzone": "datazone", "dzn": "datazone", "datazone": "datazone",
            "regnl": "regional", "regional": "regional", "rgnl": "regional"}
TIER = {"batch": "batch", "pp": "priority", "flex": "flex", "fl": "flex", "std": "standard"}
CONTEXT = {"shortco": "short", "shco": "short", "longco": "long", "loco": "long"}
NOISE = {"tokens", "token", "tkn", "1m", "1k", "unit"}


@dataclass
class Decoded:
    model: str
    field: str
    key_tier: str
    endpoint: str | None
    context: str


def decode_meter(meter: str) -> Decoded | None:
    """Decode an Azure meter name into model + price component. None if not a text-token meter."""
    if EXCLUDE.search(meter):
        return None
    s = meter.lower().replace("data zone", "datazone")
    s = re.sub(r"cdwr12h", "cd wr 12h", s)
    tokens = [t for t in re.split(r"[\s\-]+", s) if t]

    kind = cached = write = long_ttl = None
    endpoint, tier, context = None, "standard", "all"
    rest: list[str] = []
    for t in tokens:
        if t in NOISE:
            continue
        if t in KIND:
            kind = KIND[t]
        elif t in CACHED:
            cached = True
        elif t in WRITE:
            write = True
        elif t in LONG_TTL:
            long_ttl = True
        elif t in ENDPOINT:
            endpoint = ENDPOINT[t]
        elif t in TIER:
            tier = TIER[t]
        elif t in CONTEXT:
            context = CONTEXT[t]
        else:
            rest.append(t)

    if write:
        field = "cache_write_long" if long_ttl else "cache_write"
    elif cached and kind == "input":
        field = "cache_read"
    elif kind and not cached:
        field = kind
    else:
        return None
    model = normalize_model(rest)
    if not model:
        return None
    return Decoded(model, field, tier, endpoint, context)


ALIASES = {"trb16k": ["turbo", "16k"], "turbo128k": ["turbo", "128k"], "turbo16k": ["turbo", "16k"],
           "turbo4k": ["turbo", "4k"], "gpt4": ["gpt", "4"]}


def normalize_model(tokens: list[str]) -> str | None:
    if tokens and tokens[0] == "az":
        tokens = tokens[1:]
    tokens = [x for t in tokens for x in ALIASES.get(t, [t])]
    tokens = ["0125" if t == "125" else t for t in tokens]  # "…-Batch-125" is the 0125 snapshot
    if not tokens:
        return None
    out: list[str] = []
    for i, t in enumerate(tokens):
        if i == 0:
            m = re.fullmatch(r"gpt(\d.*)", t)  # gpt4o -> gpt 4o, gpt4omini -> gpt 4o mini
            if m:
                out.append("gpt")
                t = m.group(1).replace("omini", "o mini")
                out.extend(t.split())
                continue
            m = re.fullmatch(r"(\d)(\d)([a-z]+)?", t)  # 56luna -> 5.6 luna ; 54 -> 5.4
            if m:
                out.append(f"{m.group(1)}.{m.group(2)}")
                if m.group(3):
                    out.append(m.group(3))
                continue
            m = re.fullmatch(r"(\d(?:\.\d)?)([a-z]{3,})", t)  # 6astra -> 6 astra
            if m:
                out.extend([m.group(1), m.group(2)])
                continue
        out.append(t)
    if re.match(r"\d", out[0]):
        out.insert(0, "gpt")
    return "-".join(out)


def _display_name(model_id: str) -> str:
    return model_id.replace("gpt-", "GPT-", 1) if model_id.startswith("gpt-") else model_id


def fetch_items(client, region: str) -> list[dict]:
    flt = f"serviceName eq 'Foundry Models' and armRegionName eq '{region}' and type eq 'Consumption'"
    url = f"{API}?api-version=2023-01-01-preview&$filter={urllib.parse.quote(flt)}"
    items: list[dict] = []
    while url:
        data = get(client, url).json()
        items += data.get("Items", [])
        url = data.get("NextPageLink")
    return items


def parse(items: list[dict]) -> tuple[list[Observation], list[str], list[dict]]:
    warnings: list[str] = []
    # (model, tier, endpoint, region, context) -> {field: (price, effective_date)}
    grouped: dict[tuple, dict[str, tuple[float, date]]] = {}
    relevant: list[dict] = []
    undecoded = 0
    for it in items:
        if it.get("productName") not in PRODUCTS or it.get("currencyCode") != "USD":
            continue
        unit = it.get("unitOfMeasure")
        if unit not in ("1K", "1M") or "token" not in it.get("meterName", "").lower():
            continue
        d = decode_meter(it["meterName"])
        if d is None:
            if not EXCLUDE.search(it["meterName"]):
                undecoded += 1
            continue
        relevant.append(
            {k: it[k] for k in ("meterName", "productName", "armRegionName", "retailPrice",
                                "unitOfMeasure", "effectiveStartDate", "meterId")}
        )
        price = float(it["retailPrice"]) * (1000 if unit == "1K" else 1)
        price = round(price, 6)
        eff = date.fromisoformat(it["effectiveStartDate"][:10])
        gk = (d.model, d.key_tier, d.endpoint, it["armRegionName"], d.context)
        slot = grouped.setdefault(gk, {})
        if d.field in slot and slot[d.field][0] != price:
            # Same component listed twice: keep the most recent effective price.
            if eff <= slot[d.field][1]:
                continue
        slot[d.field] = (price, eff)

    if undecoded:
        warnings.append(f"azure: {undecoded} token meters could not be decoded (skipped)")

    observations = []
    for (model, tier, endpoint, region, context), fields in grouped.items():
        prices = {f: p for f, (p, _) in fields.items()}
        if "input" not in prices and "output" not in prices:
            continue  # cache-only fragments are not a usable offer
        eff = max(e for _, e in fields.values())
        observations.append(
            Observation(
                provider=PROVIDER,
                model=model,
                name=_display_name(model),
                vendor="openai",
                key=OfferKey(tier=tier, endpoint=endpoint, region=region, context=context),
                prices=prices,
                effective_from=eff,
                source_url=SOURCE_URL,
            )
        )
    relevant.sort(key=lambda r: (r["armRegionName"], r["meterName"]))
    return observations, warnings, relevant


def collect(regions: list[str] | None = None) -> CollectResult:
    regions = regions or DEFAULT_REGIONS
    items: list[dict] = []
    with http_client() as client:
        for region in regions:
            items += fetch_items(client, region)
    observations, warnings, relevant = parse(items)
    if not observations:
        raise RuntimeError("azure: no prices decoded; API or meter naming changed?")
    snapshot = json.dumps(relevant, indent=0, sort_keys=True).encode()
    return CollectResult(PROVIDER, observations, snapshot, "json", warnings)
