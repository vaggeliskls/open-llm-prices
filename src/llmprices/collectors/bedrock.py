"""Amazon Bedrock prices from the public AWS Price List bulk files (no credentials needed).

Two offers hold model prices: 'AmazonBedrock' (Amazon, Meta, Mistral, older Claude, ...)
and 'AmazonBedrockFoundationModels' (marketplace models incl. current Claude).
v0.1 covers on-demand and batch text-token prices (not provisioned throughput,
customization, image, video or audio).
"""

from __future__ import annotations

import json
import re

from ..model import CollectResult, Observation, OfferKey, slugify
from .base import get, http_client

PROVIDER = "bedrock"
BASE = "https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws"
OFFERS = ["AmazonBedrock", "AmazonBedrockFoundationModels"]
SOURCE_URL = "https://aws.amazon.com/bedrock/pricing/"
DEFAULT_REGIONS = ["us-east-1", "eu-central-1"]

EXCLUDE = re.compile(
    r"provisioned|reserved|customiz|custom model|image|video|audio|speech|training|storage|"
    r"grounding|tpm|model units|search|embedding|rerank",
    re.I,
)
UNIT_SCALE = {"1k tokens": 1000.0, "1m tokens": 1.0}


def _words(text: str) -> str:
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)  # CacheWriteInput -> Cache Write Input
    text = re.sub(r"([a-z])(\d)", r"\1 \2", text)  # Write1h -> Write 1h
    return " " + re.sub(r"[-_.:\s]+", " ", text).lower().strip() + " "


def classify(attrs: dict) -> tuple[str, str, str, str] | None:
    """-> (field, tier, endpoint, context) or None if not an in-scope token price."""
    usage = attrs.get("usagetype", "")
    usage = re.sub(r"^[A-Z0-9]+-(MP:[A-Z0-9]+_)?", "", usage)  # strip region prefixes
    text = _words(" ".join([usage, attrs.get("inferenceType") or "", attrs.get("feature") or ""]))
    if EXCLUDE.search(text):
        return None
    # "Latency optimized" variants are separate products; keep them only when the model name says so.
    if " latency optimized " in text and "latency" not in attrs.get("model", "").lower():
        return None
    if " cache read" in text:
        field = "cache_read"
    elif " cache write" in text:
        field = "cache_write_long" if " 1h " in text else "cache_write"
    elif " input" in text:
        field = "input"
    elif " output" in text or " response" in text:
        field = "output"
    else:
        return None

    tier = (attrs.get("service_tier") or "").replace("global-", "")
    if tier not in ("standard", "batch", "flex", "priority"):
        tier = "standard"
        for t in ("batch", "flex", "priority", "ultrafast"):
            if f" {t} " in text:
                tier = t
                break
    endpoint = "global" if (" global " in text or "global-" in (attrs.get("service_tier") or "")) else "regional"
    context = "long" if " long ctx " in text else "all"
    return field, tier, endpoint, context


def _vendor(attrs: dict) -> str:
    v = attrs.get("provider")
    if v:
        return slugify(v)
    m = attrs.get("model", "").lower()
    if m.startswith("nova") or m.startswith("titan"):
        return "amazon"
    if m.startswith("xai.") or "grok" in m:
        return "xai"
    return "unknown"


def _model_slug(name: str, vendor: str) -> str:
    name = re.sub(r"^(xai|google|openai|amazon|meta|mistral)\.", "", name.strip(), flags=re.I)
    slug = slugify(name)
    if vendor == "openai" and slug.startswith("openai-"):  # "OpenAI GPT 5.4" -> gpt-5.4
        slug = slug[len("openai-") :]
    # AWS lists some models by a bare name ("R1", "Command"); keep ids meaningful and unique.
    prefix = vendor.split("-")[0]  # "mistral-ai" -> "mistral"
    if "-" not in slug and vendor not in ("unknown", "amazon") and not slug.startswith(prefix):
        slug = f"{prefix}-{slug}"
    return slug


def parse(offer_docs: list[tuple[str, str, dict]]) -> tuple[list[Observation], list[str], list[dict]]:
    """offer_docs: [(offer_code, region, price_list_json)]"""
    warnings: list[str] = []
    grouped: dict[tuple, dict] = {}
    conflicted: set[tuple] = set()
    relevant: list[dict] = []
    for offer, region, doc in offer_docs:
        terms = doc.get("terms", {}).get("OnDemand", {})
        for sku, product in doc.get("products", {}).items():
            attrs = product.get("attributes", {})
            if not attrs.get("model"):
                continue
            cls = classify(attrs)
            if cls is None:
                continue
            dims = [d for t in terms.get(sku, {}).values() for d in t.get("priceDimensions", {}).values()]
            if len(dims) != 1:
                continue
            dim = dims[0]
            scale = UNIT_SCALE.get(dim.get("unit", "").lower())
            usd = dim.get("pricePerUnit", {}).get("USD")
            if scale is None or usd is None:
                continue
            price = round(float(usd) * scale, 6)
            field, tier, endpoint, context = cls
            if re.match(r"(titan |cohere )?embed|rerank", attrs["model"], re.I):
                continue
            model = _model_slug(attrs["model"], _vendor(attrs))
            gk = (model, tier, endpoint, region, context)
            entry = grouped.setdefault(gk, {"name": attrs["model"], "vendor": _vendor(attrs), "prices": {}})
            if field in entry["prices"] and entry["prices"][field] != price:
                # Two different prices for the same thing: never pick one, drop the offer.
                if gk not in conflicted:
                    warnings.append(f"bedrock: conflicting {field} price for {model} [{tier}/{endpoint}/{region}], offer skipped")
                conflicted.add(gk)
                continue
            entry["prices"][field] = price
            relevant.append({"offer": offer, "region": region, "sku": sku, "usagetype": attrs.get("usagetype"),
                             "model": attrs["model"], "unit": dim.get("unit"), "usd": usd})

    # When a long-context price exists, the plain price is the short-context one.
    has_long = {(m, t, e, r) for (m, t, e, r, c) in grouped if c == "long"}
    observations = []
    for (model, tier, endpoint, region, context), entry in grouped.items():
        prices = entry["prices"]
        if (model, tier, endpoint, region, context) in conflicted:
            continue
        if "input" not in prices or "output" not in prices:
            continue  # a text model has both; half-listed rows are other products or incomplete listings
        if context == "all" and (model, tier, endpoint, region) in has_long:
            context = "short"
        observations.append(
            Observation(
                provider=PROVIDER,
                model=model,
                name=entry["name"],
                vendor=entry["vendor"],
                key=OfferKey(tier=tier, endpoint=endpoint, region=region, context=context),
                prices=prices,
                source_url=SOURCE_URL,
            )
        )
    relevant.sort(key=lambda r: (r["region"], r["offer"], r["usagetype"] or ""))
    return observations, warnings, relevant


def collect(regions: list[str] | None = None) -> CollectResult:
    regions = regions or DEFAULT_REGIONS
    docs = []
    with http_client() as client:
        for offer in OFFERS:
            for region in regions:
                url = f"{BASE}/{offer}/current/{region}/index.json"
                docs.append((offer, region, get(client, url).json()))
    observations, warnings, relevant = parse(docs)
    if not observations:
        raise RuntimeError("bedrock: no prices parsed; price list format changed?")
    return CollectResult(PROVIDER, observations, json.dumps(relevant, indent=0).encode(), "json", warnings)
