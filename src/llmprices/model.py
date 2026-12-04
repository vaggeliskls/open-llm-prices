"""Core vocabulary shared by collectors, the history store and the site build.

All prices are USD per 1M tokens.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

# Price components we track. Cache write TTLs differ between vendors
# (Anthropic: 5m / 1h, OpenAI: 30m / 12h), so we store "short TTL" and "long TTL".
PRICE_FIELDS = ("input", "output", "cache_read", "cache_write", "cache_write_long")

TIERS = ("standard", "batch", "flex", "priority", "fast", "ultrafast")
ENDPOINTS = ("global", "datazone", "regional")
CONTEXTS = ("all", "short", "long")

# How a period's start date was established.
#   official   - the provider states the date (e.g. Azure effectiveStartDate)
#   observed   - first seen by our collector; the change happened since the previous check
#   first_seen - price already existed when tracking began; true start date unknown
PRECISIONS = ("official", "observed", "first_seen", "backfill")

MODEL_STATUSES = ("active", "limited", "retired")


@dataclass(frozen=True, order=True)
class OfferKey:
    """Identifies one purchasable variant of a model at a provider."""

    tier: str = "standard"
    endpoint: str | None = None
    region: str | None = None
    context: str = "all"

    def as_dict(self) -> dict:
        d = {"tier": self.tier, "endpoint": self.endpoint, "region": self.region, "context": self.context}
        return {k: v for k, v in d.items() if v is not None}

    @classmethod
    def from_dict(cls, d: dict) -> "OfferKey":
        return cls(
            tier=d.get("tier", "standard"),
            endpoint=d.get("endpoint"),
            region=d.get("region"),
            context=d.get("context", "all"),
        )

    def label(self) -> str:
        return " / ".join(str(x) for x in (self.tier, self.endpoint, self.region, self.context) if x)


@dataclass
class Observation:
    """One offer's current prices, as returned by a collector."""

    provider: str
    model: str  # slug, unique within provider
    name: str  # display name
    key: OfferKey
    prices: dict[str, float]
    source_url: str
    vendor: str | None = None  # who built the model (e.g. Anthropic on Bedrock)
    status: str = "active"
    context_threshold: int | None = None  # input-token boundary between short/long context
    effective_from: date | None = None  # only when the source states it
    family: str | None = None  # cross-provider link; derived from the model id when not given


@dataclass
class CollectResult:
    provider: str
    observations: list[Observation]
    snapshot: bytes  # raw evidence, stored when data changes
    snapshot_ext: str
    warnings: list[str] = field(default_factory=list)


def slugify(name: str) -> str:
    s = name.strip().lower()
    s = re.sub(r"[^a-z0-9.]+", "-", s)
    return s.strip("-.")


def canonical_claude(slug: str) -> str:
    """Anthropic renamed older models ("Claude 3.5 Sonnet" -> "Claude Sonnet 3.5").
    Use the current tier-first order everywhere: claude-3.5-sonnet -> claude-sonnet-3.5."""
    m = re.fullmatch(r"claude-(\d+(?:\.\d+)?)-(opus|sonnet|haiku)(-.*)?", slug)
    return f"claude-{m.group(2)}-{m.group(1)}{m.group(3) or ''}" if m else slug


def family_of(model_id: str) -> str:
    """Cross-provider identity: strips snapshot date suffixes (gpt-4o-1120 -> gpt-4o)
    and normalises naming differences between providers."""
    return canonical_claude(re.sub(r"-(\d{4}|\d{8}|\d{4}-\d{2}-\d{2})$", "", model_id))


def prices_equal(a: dict[str, float], b: dict[str, float], tol: float = 1e-9) -> bool:
    if set(a) != set(b):
        return False
    return all(abs(float(a[k]) - float(b[k])) <= tol * max(1.0, abs(float(a[k]))) for k in a)
