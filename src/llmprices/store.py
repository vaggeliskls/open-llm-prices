"""The history store: one YAML file per provider/model under data/models/.

File layout:

    provider: anthropic
    model: claude-opus-4.5
    name: Claude Opus 4.5
    vendor: anthropic
    family: claude-opus-4.5
    status: active
    offers:
      - tier: standard
        context: all
        history:
          - from: '2026-12-04'
            to: null              # null = current price
            precision: first_seen # how 'from' was established (see model.PRECISIONS)
            observed: '2026-12-04' # when our collector first saw this price
            source: https://...
            prices: {input: 5.0, output: 25.0, cache_read: 0.5}

Periods are half-open [from, to). Only the last period of an offer may be open.
An offer whose last period is closed is no longer sold (removed by the provider).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import yaml

from .model import (
    CONTEXTS,
    ENDPOINTS,
    MODEL_STATUSES,
    PRECISIONS,
    PRICE_FIELDS,
    TIERS,
    Observation,
    OfferKey,
    family_of,
    prices_equal,
)

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data"
MODELS_DIR = DATA_DIR / "models"

# Refuse to apply a collection that would close more than this share of a provider's
# live offers in one go: that is almost always a parser break, not a real change.
MAX_REMOVAL_SHARE = 0.3
# Flag (but still apply) price moves outside this ratio for human review.
SUSPICIOUS_RATIO = 5.0


class CollectorAnomaly(Exception):
    """Raised when a collection looks broken and must not be written."""


# ---------------------------------------------------------------- YAML I/O


class _Dumper(yaml.SafeDumper):
    pass


def _str_presenter(dumper, data):
    return dumper.represent_scalar("tag:yaml.org,2002:str", data)


_Dumper.add_representer(str, _str_presenter)


def _iso(d) -> str | None:
    if d is None:
        return None
    return d.isoformat() if isinstance(d, date) else str(d)


def model_path(provider: str, model: str, models_dir: Path = MODELS_DIR) -> Path:
    return models_dir / provider / f"{model}.yaml"


def load_model(path: Path) -> dict:
    with path.open() as f:
        doc = yaml.safe_load(f)
    # YAML parses bare dates; normalise to ISO strings.
    for offer in doc.get("offers", []):
        for p in offer.get("history", []):
            p["from"] = _iso(p.get("from"))
            p["to"] = _iso(p.get("to"))
            if "observed" in p:
                p["observed"] = _iso(p["observed"])
    return doc


def save_model(doc: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc["offers"].sort(key=lambda o: _offer_sort_key(OfferKey.from_dict(o)))
    text = yaml.dump(doc, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=120)
    path.write_text(text)


def _offer_sort_key(k: OfferKey):
    return (
        TIERS.index(k.tier) if k.tier in TIERS else 99,
        k.endpoint or "",
        k.region or "",
        CONTEXTS.index(k.context) if k.context in CONTEXTS else 99,
    )


def iter_models(models_dir: Path = MODELS_DIR, provider: str | None = None):
    base = models_dir / provider if provider else models_dir
    if not base.exists():
        return
    for path in sorted(base.rglob("*.yaml")):
        yield path, load_model(path)


# ---------------------------------------------------------------- merging


@dataclass
class ChangeReport:
    provider: str
    added: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    suspicious: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def has_changes(self) -> bool:
        return bool(self.added or self.changed or self.removed)


def _fmt_prices(p: dict) -> str:
    return ", ".join(f"{k} ${v:g}" for k, v in p.items())


def apply_observations(
    provider: str,
    observations: list[Observation],
    today: date,
    models_dir: Path = MODELS_DIR,
    allow_mass_removal: bool = False,
) -> ChangeReport:
    """Merge a collector's observations into the history files."""
    report = ChangeReport(provider)
    existing = {doc["model"]: (path, doc) for path, doc in iter_models(models_dir, provider)}
    initial = not existing  # first ever collection for this provider

    # Group observations by model; detect duplicate keys from the parser.
    by_model: dict[str, dict[OfferKey, Observation]] = {}
    for obs in observations:
        slot = by_model.setdefault(obs.model, {})
        if obs.key in slot:
            if not prices_equal(slot[obs.key].prices, obs.prices):
                report.warnings.append(
                    f"conflicting prices for {obs.model} [{obs.key.label()}]; kept the first"
                )
            continue
        slot[obs.key] = obs

    # Guard against parser breakage before writing anything.
    live_before = {
        (doc["model"], OfferKey.from_dict(o))
        for _, doc in existing.values()
        for o in doc["offers"]
        if o["history"] and o["history"][-1]["to"] is None
    }
    seen = {(m, k) for m, offers in by_model.items() for k in offers}
    disappearing = live_before - seen
    if live_before and not allow_mass_removal:
        share = len(disappearing) / len(live_before)
        if share > MAX_REMOVAL_SHARE:
            raise CollectorAnomaly(
                f"{provider}: {len(disappearing)}/{len(live_before)} live offers missing "
                f"({share:.0%}); refusing to apply. The source format probably changed."
            )

    touched: dict[str, tuple[Path, dict]] = {}

    for model_id, offers in by_model.items():
        first = next(iter(offers.values()))
        if model_id in existing:
            path, doc = existing[model_id]
        else:
            path = model_path(provider, model_id, models_dir)
            doc = {
                "provider": provider,
                "model": model_id,
                "name": first.name,
                "vendor": first.vendor or provider,
                "family": first.family or family_of(model_id),
                "status": first.status,
                "offers": [],
            }
        dirty = False
        if doc.get("status") != first.status:
            report.changed.append(f"{model_id}: status {doc.get('status')} -> {first.status}")
            doc["status"] = first.status
            dirty = True
        if doc.get("name") != first.name:
            doc["name"] = first.name  # display name only; not a price change
            dirty = True
        index = {OfferKey.from_dict(o): o for o in doc["offers"]}

        for key, obs in offers.items():
            label = f"{model_id} [{key.label()}]"
            offer = index.get(key)
            if offer is None:
                offer = {**key.as_dict(), "history": []}
                if obs.context_threshold:
                    offer["context_threshold"] = obs.context_threshold
                doc["offers"].append(offer)
                index[key] = offer
            if obs.context_threshold and offer.get("context_threshold") != obs.context_threshold:
                if "context_threshold" in offer:
                    report.changed.append(
                        f"{label}: context threshold {offer['context_threshold']} -> {obs.context_threshold}")
                offer["context_threshold"] = obs.context_threshold
                dirty = True
            history = offer["history"]
            last = history[-1] if history else None

            if last is not None and last["to"] is None and prices_equal(last["prices"], obs.prices):
                continue  # unchanged

            if obs.effective_from and obs.effective_from <= today:
                start, precision = obs.effective_from.isoformat(), "official"
            elif obs.effective_from:
                # A price listed ahead of its effective date: record it from the day we saw it,
                # so a period never starts in the future.
                start, precision = today.isoformat(), "observed"
            elif initial:
                start, precision = today.isoformat(), "first_seen"
            else:
                start, precision = today.isoformat(), "observed"

            if last is not None and last["to"] is None:
                # Price change: close the open period.
                if start <= last["from"]:
                    start, precision = today.isoformat(), "observed"
                last["to"] = start
                ratio = _max_ratio(last["prices"], obs.prices)
                msg = f"{label}: {_fmt_prices(last['prices'])} -> {_fmt_prices(obs.prices)}"
                report.changed.append(msg)
                if ratio >= SUSPICIOUS_RATIO:
                    report.suspicious.append(f"{msg} (x{ratio:.1f})")
            else:
                if last is not None and start < last["to"]:
                    start, precision = today.isoformat(), "observed"
                report.added.append(f"{label}: {_fmt_prices(obs.prices)}")

            history.append(
                {
                    "from": start,
                    "to": None,
                    "precision": precision,
                    "observed": today.isoformat(),
                    "source": obs.source_url,
                    "prices": {k: obs.prices[k] for k in PRICE_FIELDS if k in obs.prices},
                }
            )
            dirty = True

        if dirty:
            touched[model_id] = (path, doc)

    # Offers no longer listed by the provider: close their open period.
    for model_id, key in sorted(disappearing):
        path, doc = touched.get(model_id) or existing[model_id]
        for o in doc["offers"]:
            if OfferKey.from_dict(o) == key and o["history"][-1]["to"] is None:
                o["history"][-1]["to"] = max(today.isoformat(), o["history"][-1]["from"])
                report.removed.append(f"{model_id} [{key.label()}]")
        touched[model_id] = (path, doc)

    for path, doc in touched.values():
        save_model(doc, path)
    return report


def _max_ratio(old: dict, new: dict) -> float:
    ratios = []
    for k in set(old) & set(new):
        a, b = float(old[k]), float(new[k])
        if a > 0 and b > 0:
            ratios.append(max(a / b, b / a))
    return max(ratios, default=1.0)


# ---------------------------------------------------------------- validation


def validate_doc(doc: dict, where: str) -> list[str]:
    errors: list[str] = []

    def err(msg):
        errors.append(f"{where}: {msg}")

    for k in ("provider", "model", "name", "family", "status", "offers"):
        if k not in doc:
            err(f"missing '{k}'")
    if errors:
        return errors
    if doc["status"] not in MODEL_STATUSES:
        err(f"bad status {doc['status']!r}")
    seen_keys = set()
    for i, o in enumerate(doc["offers"]):
        key = OfferKey.from_dict(o)
        tag = f"offer {key.label()}"
        if key in seen_keys:
            err(f"duplicate {tag}")
        seen_keys.add(key)
        if key.tier not in TIERS:
            err(f"{tag}: bad tier {key.tier!r}")
        if key.endpoint is not None and key.endpoint not in ENDPOINTS:
            err(f"{tag}: bad endpoint {key.endpoint!r}")
        if key.context not in CONTEXTS:
            err(f"{tag}: bad context {key.context!r}")
        hist = o.get("history") or []
        if not hist:
            err(f"{tag}: empty history")
        for j, p in enumerate(hist):
            ptag = f"{tag} period {j}"
            if not p.get("from"):
                err(f"{ptag}: missing 'from'")
                continue
            try:
                date.fromisoformat(p["from"])
                if p.get("to"):
                    date.fromisoformat(p["to"])
            except ValueError:
                err(f"{ptag}: dates must be YYYY-MM-DD")
                continue
            if p.get("precision") not in PRECISIONS:
                err(f"{ptag}: bad precision {p.get('precision')!r}")
            if not str(p.get("source") or "").startswith(("https://", "http://")):
                err(f"{ptag}: every price needs an http(s) source URL")
            if p.get("observed"):
                try:
                    date.fromisoformat(p["observed"])
                except ValueError:
                    err(f"{ptag}: 'observed' must be YYYY-MM-DD")
            prices = p.get("prices") or {}
            if not prices:
                err(f"{ptag}: no prices")
            for k, v in prices.items():
                if k not in PRICE_FIELDS:
                    err(f"{ptag}: unknown price field {k!r}")
                elif isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
                    err(f"{ptag}: {k} must be a number >= 0")
            if p.get("to") and p["to"] < p["from"]:
                err(f"{ptag}: 'to' before 'from'")
            if j < len(hist) - 1:
                nxt = hist[j + 1]
                if p.get("to") is None:
                    err(f"{ptag}: only the last period may be open")
                elif nxt.get("from") and nxt["from"] < p["to"]:
                    err(f"{ptag}: overlaps the next period")
    return errors


def validate_all(models_dir: Path = MODELS_DIR) -> list[str]:
    errors = []
    for path, doc in iter_models(models_dir):
        rel = path.relative_to(models_dir)
        errors += validate_doc(doc, str(rel))
        if rel.parts[0] != doc.get("provider") or path.stem != doc.get("model"):
            errors.append(f"{rel}: file path must be <provider>/<model>.yaml")
    return errors
