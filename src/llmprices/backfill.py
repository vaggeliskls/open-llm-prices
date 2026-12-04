"""Reconstruct price history from archived copies of the sources.

Sources (only ones our parsers read without guessing):
  anthropic  Wayback Machine copies of the pricing page (markdown), llms-full.txt and
             older HTML pages that contain real tables
  openai     Wayback Machine copies of the markdown pricing page
  bedrock    AWS's own version history of the price list files

How archive snapshots become history, per offer:
  - a price seen in the first snapshot was "already in effect": precision first_seen
  - a price that differs from the previous snapshot starts on the day of the snapshot
    that first shows it: precision backfill (the change happened between the two snapshots)
  - an offer missing from a snapshot is treated as removed only if it never returns at the
    same price (parsers can miss a row in one odd snapshot)
  - the reconstructed periods are joined to the live history: if the last archived price
    equals the first live one, that live period simply starts earlier

Backfilled periods have no `observed` field (our collector never saw them live). Running
the backfill again first removes its earlier output, so it is safe to repeat.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .collectors import anthropic, bedrock, openai
from .collectors.base import USER_AGENT, html_tables_to_markdown, http_client
from .model import PRICE_FIELDS, Observation, OfferKey, family_of, prices_equal
from .store import MODELS_DIR, ROOT, iter_models, model_path, save_model

CACHE_DIR = ROOT / ".cache" / "backfill"
WAYBACK_CDX = "http://web.archive.org/cdx/search/cdx"


@dataclass
class Snapshot:
    day: date
    observations: list[Observation]
    source: str  # where this archived copy can be seen


# ---------------------------------------------------------------- fetching (cached)


def _cached_get(client, url: str, cache: Path, pause: float = 1.0) -> bytes | None:
    """GET with an on-disk cache; returns None when the archive cannot serve the copy."""
    cache.mkdir(parents=True, exist_ok=True)
    f = cache / (hashlib.sha256(url.encode()).hexdigest()[:24] + ".gz")
    if f.exists():
        data = gzip.decompress(f.read_bytes())
        return data or None
    data = b""
    for attempt in range(3):
        try:
            r = client.get(url)
            if r.status_code == 200:
                data = r.content
                break
            if r.status_code in (403, 404):
                break
        except Exception:
            pass
        time.sleep(3 * (attempt + 1))
    f.write_bytes(gzip.compress(data))
    time.sleep(pause)  # be polite to the archive
    return data or None


def wayback_snapshots(client, url: str, cache: Path, before: date) -> list[tuple[date, str]]:
    """[(day, archived raw-content URL)] for distinct captures of a URL, one per day."""
    q = f"{WAYBACK_CDX}?url={url}&output=json&filter=statuscode:200&collapse=digest&fl=timestamp"
    raw = _cached_get(client, q, cache)
    if not raw:
        return []
    by_day: dict[date, str] = {}
    for (ts,) in json.loads(raw)[1:]:
        day = date(int(ts[:4]), int(ts[4:6]), int(ts[6:8]))
        if day < before:
            by_day.setdefault(day, f"https://web.archive.org/web/{ts}id_/https://{url}")
    return sorted(by_day.items())


def _wayback_series(urls: list[tuple[str, bool]], parse, cache: Path, before: date, log) -> list[Snapshot]:
    """urls: [(url, is_html)]. Parses every capture; unparseable captures are skipped."""
    snaps: dict[date, Snapshot] = {}
    with http_client() as client:
        for url, is_html in urls:
            captures = wayback_snapshots(client, url, cache, before)
            ok = 0
            for day, archived in captures:
                raw = _cached_get(client, archived, cache)
                if not raw:
                    continue
                text = raw.decode("utf-8", "replace")
                try:
                    observations, _ = parse(html_tables_to_markdown(text) if is_html else text)
                except Exception:
                    continue  # this capture has no readable price table
                if not observations:
                    continue
                view_url = archived.replace("id_/", "/")
                for o in observations:
                    o.source_url = view_url
                # later sources in the list are more specific: they win on the same day
                snaps[day] = Snapshot(day, observations, view_url)
                ok += 1
            log(f"  {url}: {ok}/{len(captures)} archived copies readable")
    return [snaps[d] for d in sorted(snaps)]


def anthropic_series(cache: Path, before: date, log) -> list[list[Snapshot]]:
    urls = [
        ("docs.anthropic.com/llms-full.txt", False),
        ("docs.claude.com/llms-full.txt", False),
        ("platform.claude.com/llms-full.txt", False),
        ("docs.anthropic.com/en/docs/about-claude/pricing", True),
        ("platform.claude.com/docs/en/about-claude/pricing.md", False),
    ]
    return [_wayback_series(urls, anthropic.parse, cache, before, log)]


def openai_series(cache: Path, before: date, log) -> list[list[Snapshot]]:
    urls = [("developers.openai.com/api/docs/pricing.md", False)]
    return [_wayback_series(urls, openai.parse, cache, before, log)]


def bedrock_series(cache: Path, before: date, log, regions: list[str] | None = None) -> list[list[Snapshot]]:
    """One series per AWS offer: each has its own version history."""
    regions = regions or bedrock.DEFAULT_REGIONS
    all_series = []
    with http_client() as client:
        for offer in bedrock.OFFERS:
            raw = _cached_get(client, f"{bedrock.BASE}/{offer}/index.json", cache, pause=0)
            if not raw:
                log(f"  {offer}: no version index")
                continue
            versions = json.loads(raw).get("versions", {})
            snaps: dict[date, Snapshot] = {}
            for vid in sorted(versions):
                day = date.fromisoformat(versions[vid]["versionEffectiveBeginDate"][:10])
                if day >= before:
                    continue
                docs = []
                for region in regions:
                    data = _cached_get(client, f"{bedrock.BASE}/{offer}/{vid}/{region}/index.json", cache, pause=0.2)
                    if data:
                        docs.append((offer, region, json.loads(data)))
                if not docs:
                    continue
                observations, _, _ = bedrock.parse(docs)
                if not observations:
                    continue
                src = f"{bedrock.BASE}/{offer}/{vid}/index.json"
                for o in observations:
                    o.source_url = src
                snaps[day] = Snapshot(day, observations, src)  # a later version on the same day wins
            log(f"  {offer}: {len(snaps)}/{len(versions)} price list versions readable")
            all_series.append([snaps[d] for d in sorted(snaps)])
    return all_series


SERIES = {"anthropic": anthropic_series, "openai": openai_series, "bedrock": bedrock_series}


# ---------------------------------------------------------------- history reconstruction


def _clean(prices: dict) -> dict:
    return {k: prices[k] for k in PRICE_FIELDS if k in prices}


def periods_from_series(series: list[Snapshot]) -> dict[tuple[str, OfferKey], dict]:
    """-> {(model, key): {"obs": last Observation, "periods": [period...]}}; the last period of an
    offer is left open (to=None) when the offer is present in the final snapshot."""
    timeline: dict[tuple[str, OfferKey], list[tuple[int, Observation]]] = {}
    for i, snap in enumerate(series):
        seen = set()
        for o in snap.observations:
            k = (o.model, o.key)
            if k in seen:
                continue
            seen.add(k)
            timeline.setdefault(k, []).append((i, o))

    out = {}
    for k, points in timeline.items():
        periods: list[dict] = []
        prev_i = None
        for i, o in points:
            prices = _clean(o.prices)
            cur = periods[-1] if periods else None
            gap = prev_i is not None and i > prev_i + 1
            if cur and cur["to"] is None and prices_equal(cur["prices"], prices):
                pass  # unchanged (a gap at the same price is treated as a parser miss)
            else:
                if cur and cur["to"] is None:
                    # changed: if the offer was absent in between, it ended at the first absence
                    cur["to"] = series[prev_i + 1].day.isoformat() if gap else series[i].day.isoformat()
                periods.append({
                    "from": series[i].day.isoformat(),
                    "to": None,
                    "precision": "first_seen" if i == 0 else "backfill",
                    "source": o.source_url,
                    "prices": prices,
                })
            prev_i = i
        if prev_i < len(series) - 1:  # gone before the archive ends
            periods[-1]["to"] = series[prev_i + 1].day.isoformat()
        out[k] = {"obs": points[-1][1], "periods": periods}
    return out


def reset_backfill(provider: str, models_dir: Path = MODELS_DIR) -> None:
    """Undo an earlier backfill: drop archive-only periods, restore live periods' own start."""
    for path, doc in list(iter_models(models_dir, provider)):
        changed = False
        for offer in doc["offers"]:
            kept = [p for p in offer["history"] if p.get("observed")]
            changed |= len(kept) != len(offer["history"])
            offer["history"] = kept
            if kept and kept[0].get("backfilled_from"):
                kept[0]["from"], kept[0]["precision"] = kept[0]["observed"], "first_seen"
                del kept[0]["backfilled_from"]
                changed = True
        doc["offers"] = [o for o in doc["offers"] if o["history"]]
        if not doc["offers"]:
            path.unlink()
        elif changed:
            save_model(doc, path)


def apply_backfill(provider: str, all_series: list[list[Snapshot]], models_dir: Path = MODELS_DIR) -> dict:
    """Merge reconstructed periods in front of the live history. Returns counts."""
    reset_backfill(provider, models_dir)
    docs = {doc["model"]: (path, doc) for path, doc in iter_models(models_dir, provider)}
    live_start = min(
        (p["observed"] for _, d in docs.values() for o in d["offers"] for p in o["history"] if p.get("observed")),
        default=date.today().isoformat(),
    )
    stats = {"periods": 0, "offers": 0, "models_added": 0, "extended": 0}
    claimed: set[tuple[str, OfferKey]] = set()
    touched: dict[str, tuple[Path, dict]] = {}

    for series in all_series:
        series = [s for s in series if s.day.isoformat() < live_start]
        if not series:
            continue
        for (model_id, key), item in periods_from_series(series).items():
            if (model_id, key) in claimed:
                continue  # an earlier series already covers this offer
            claimed.add((model_id, key))
            obs, periods = item["obs"], item["periods"]
            if model_id in docs:
                path, doc = docs[model_id]
            else:
                path = model_path(provider, model_id, models_dir)
                doc = {"provider": provider, "model": model_id, "name": obs.name, "vendor": obs.vendor or provider,
                       "family": family_of(model_id), "status": "retired", "offers": []}
                docs[model_id] = (path, doc)
                stats["models_added"] += 1
            offer = next((o for o in doc["offers"] if OfferKey.from_dict(o) == key), None)
            if offer is None:
                offer = {**key.as_dict(), "history": []}
                if obs.context_threshold:
                    offer["context_threshold"] = obs.context_threshold
                doc["offers"].append(offer)
            live = offer["history"]
            first_live = live[0] if live else None
            boundary = first_live["from"] if first_live else live_start

            periods = [p for p in periods if p["from"] < boundary]
            if not periods:
                continue
            last = periods[-1]
            if last["to"] is None or last["to"] > boundary:
                if first_live and first_live["precision"] == "first_seen" and prices_equal(last["prices"], first_live["prices"]):
                    # same price as the first live period: that period simply began earlier
                    first_live["backfilled_from"] = last["from"]
                    first_live["from"], first_live["precision"] = last["from"], last["precision"]
                    periods.pop()
                    stats["extended"] += 1
                else:
                    last["to"] = boundary  # changed (or ended) between the last archive copy and live tracking
            offer["history"] = periods + live
            stats["periods"] += len(periods)
            stats["offers"] += 1
            touched[model_id] = (path, doc)

    for path, doc in touched.values():
        doc["offers"] = [o for o in doc["offers"] if o["history"]]
        if doc["offers"]:
            save_model(doc, path)
    return stats


def run(provider: str, log=print, models_dir: Path = MODELS_DIR, cache: Path = CACHE_DIR, regions=None) -> dict:
    if provider not in SERIES:
        raise ValueError(f"no archive source for {provider!r} (available: {', '.join(SERIES)})")
    before = date.today()
    log(f"→ {provider}: reading archives ({USER_AGENT.split('/')[0]})")
    kwargs = {"regions": regions} if provider == "bedrock" and regions else {}
    series = SERIES[provider](cache / provider, before, log, **kwargs)
    stats = apply_backfill(provider, series, models_dir)
    spans = [f"{s[0].day} → {s[-1].day} ({len(s)} snapshots)" for s in series if s]
    log(f"  history: {'; '.join(spans) or 'nothing usable'}")
    log(f"  {stats['periods']} past periods on {stats['offers']} offers, {stats['extended']} live periods "
        f"extended back, {stats['models_added']} discontinued models added")
    return stats
