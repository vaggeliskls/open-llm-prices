"""Build the static API (JSON), the Atom feed and the website into an output folder.

    dist/
      index.html, app.js, style.css      website
      feed.xml                           Atom feed of price changes
      api/v1/index.json                  metadata + endpoint list
      api/v1/providers.json
      api/v1/models.json                 one row per provider/model with its headline price
      api/v1/prices.json                 every current offer, flat
      api/v1/changes.json                change events, newest first
      api/v1/models/<provider>/<model>.json   full history of one model
      api/v1/all.json                    everything in one file
"""

from __future__ import annotations

import csv
import json
import shutil
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape

from . import __version__
from .model import CONTEXTS, PRICE_FIELDS, TIERS, OfferKey
from .store import MODELS_DIR, ROOT, iter_models

SITE_DIR = ROOT / "site"
ENDPOINT_PREF = {"global": 0, None: 1, "datazone": 2, "regional": 3}


def _is_open(offer: dict) -> bool:
    return bool(offer["history"]) and offer["history"][-1]["to"] is None


def headline_offer(doc: dict, primary_region: str | None) -> dict | None:
    """The offer shown in summary tables: standard tier, short/all context, global endpoint."""
    live = [o for o in doc["offers"] if _is_open(o)]
    if not live:
        return None

    def rank(o):
        k = OfferKey.from_dict(o)
        return (
            TIERS.index(k.tier) if k.tier in TIERS else 99,
            0 if k.context in ("all", "short") else 1,
            ENDPOINT_PREF.get(k.endpoint, 9),
            0 if k.region in (None, primary_region) else 1,
            k.region or "",
            CONTEXTS.index(k.context) if k.context in CONTEXTS else 9,
        )

    return sorted(live, key=rank)[0]


def _offer_summary(offer: dict) -> dict:
    cur = offer["history"][-1]
    return {
        **OfferKey.from_dict(offer).as_dict(),
        **({"context_threshold": offer["context_threshold"]} if offer.get("context_threshold") else {}),
        "prices": cur["prices"],
        "since": cur["from"],
        "precision": cur["precision"],
        "source": cur["source"],
    }


def derive_events(docs: list[dict], tracking_start: dict[str, str]) -> list[dict]:
    """Turn history periods into change events (price change, added, removed)."""
    events = []
    for doc in docs:
        base = {"provider": doc["provider"], "model": doc["model"], "name": doc["name"]}
        for offer in doc["offers"]:
            key = OfferKey.from_dict(offer).as_dict()
            hist = offer["history"]
            for i, p in enumerate(hist):
                prev = hist[i - 1] if i else None
                nxt = hist[i + 1] if i + 1 < len(hist) else None
                if prev is not None and prev["to"] == p["from"]:
                    if prev["prices"] != p["prices"]:  # same-day removal and return is not a change
                        events.append({**base, "type": "change", "date": p["from"], "offer": key,
                                       "old": prev["prices"], "new": p["prices"], "precision": p["precision"],
                                       "source": p["source"]})
                elif (
                    prev is not None  # returned after a gap
                    or p["precision"] == "backfill"  # first appeared between two archive snapshots
                    or (p["precision"] != "first_seen" and p.get("observed", "") > tracking_start.get(doc["provider"], "9"))
                ):
                    # A newly listed offer can carry an old official price date: it was added when we saw it.
                    when = max(p["from"], p.get("observed", p["from"])) if p["precision"] == "official" else p["from"]
                    events.append({**base, "type": "added", "date": when, "offer": key,
                                   "new": p["prices"], "precision": p["precision"], "source": p["source"]})
                if p["to"] is not None and (nxt is None or nxt["from"] != p["to"]):
                    events.append({**base, "type": "removed", "date": p["to"], "offer": key, "old": p["prices"]})
    events.sort(key=lambda e: (e["date"], e["provider"], e["model"]), reverse=True)
    return events


DIFF_TOLERANCE = 0.005  # ignore rounding noise below 0.5%
MATRIX_TIERS = ("standard", "batch")
# Endpoint modes for the comparison matrix. First-party APIs (endpoint None) have one price and
# appear in both modes.
MATRIX_MODES = {"global": (None, "global"), "regional": (None, "regional", "datazone")}


def _matrix_cells(rows: list[dict], family: str, providers: list[str], primary_regions: dict) -> dict:
    """{provider: {tier: {mode: cell | {"missing": reason}}}} with one representative price per cell."""
    cells: dict = {}
    for prov in providers:
        prov_rows = [r for r in rows if r["provider"] == prov]
        cells[prov] = {}
        for tier in MATRIX_TIERS:
            cells[prov][tier] = {}
            tier_rows = [r for r in prov_rows if r["tier"] == tier and r["context"] in ("all", "short")]
            for mode, endpoints in MATRIX_MODES.items():
                cands = [r for r in tier_rows if r.get("endpoint") in endpoints]
                if not cands:
                    reason = "other endpoints only" if tier_rows else ("not offered" if prov_rows else "not sold")
                    cells[prov][tier][mode] = {"missing": reason}
                    continue
                best = sorted(cands, key=lambda r: (
                    r["model"] != family,                             # exact version first
                    -date.fromisoformat(r["since"]).toordinal(),      # else the most recently priced one
                    r.get("region") not in (None, primary_regions.get(prov)),
                    r.get("endpoint") == "regional",                 # prefer data zone over single region
                    r["model"], r.get("region") or "",
                ))[0]
                cells[prov][tier][mode] = {
                    "model": best["model"],
                    "endpoint": best.get("endpoint"),
                    "region": best.get("region"),
                    "context": best["context"],
                    "prices": {k: best["prices"][k] for k in ("input", "output", "cache_read") if k in best["prices"]},
                    **({"vs_maker": best["vs_maker"]} if "vs_maker" in best else {}),
                }
    return cells


def build_comparisons(
    docs: list[dict], provider_order: dict[str, int], primary_regions: dict | None = None
) -> tuple[list[dict], dict[str, dict], list[dict]]:
    """Cross-provider views of the same model.

    Returns (index, per-family detail, differences). The model maker's own API (the provider whose
    id equals the model's vendor, e.g. anthropic for Claude) is the reference. Differences are only
    computed between identical model ids on global/first-party endpoints, so dated snapshots or
    regional premiums are never reported as price differences.
    """
    by_family: dict[str, list[dict]] = defaultdict(list)
    for d in docs:
        by_family[d["family"]].append(d)

    index, details, differences = [], {}, []
    for family, fdocs in by_family.items():
        providers = sorted({d["provider"] for d in fdocs}, key=lambda p: provider_order.get(p, 99))
        if len(providers) < 2:
            continue
        vendor = next((d.get("vendor") for d in fdocs if d.get("vendor")), None)
        maker = vendor if vendor in providers else None
        maker_docs = {d["model"]: d for d in fdocs if d["provider"] == maker}

        rows = []
        for d in sorted(fdocs, key=lambda d: (provider_order.get(d["provider"], 99), d["model"])):
            for o in d["offers"]:
                if not _is_open(o):
                    continue
                rows.append({"provider": d["provider"], "model": d["model"], **_offer_summary(o)})

        # Reference price per (model, tier, context) from the maker's own API.
        reference: dict[tuple, dict] = {}
        for m, md in maker_docs.items():
            for o in md["offers"]:
                if _is_open(o):
                    k = OfferKey.from_dict(o)
                    reference[(m, k.tier, k.context)] = o["history"][-1]["prices"]
        def ref_for(model, tier, context):
            # "all" (no context split) and "short" (base price below the long-context threshold) are the same price
            alt = {"all": "short", "short": "all"}.get(context)
            return reference.get((model, tier, context)) or (alt and reference.get((model, tier, alt)))

        for r in rows:
            ref = ref_for(r["model"], r["tier"], r["context"])
            if ref and r["provider"] != maker:
                r["vs_maker"] = {
                    f: round(r["prices"][f] / ref[f], 4)
                    for f in r["prices"]
                    if f in ref and ref[f] > 0
                }

        # Unexpected differences: same model id, global/first-party endpoint, different price.
        grouped: dict[tuple, dict] = {}
        for r in rows:
            if r["provider"] == maker or r.get("endpoint") not in (None, "global") or "vs_maker" not in r:
                continue
            fields = {f: x for f, x in r["vs_maker"].items() if abs(x - 1) > DIFF_TOLERANCE}
            if not fields:
                continue
            ref = ref_for(r["model"], r["tier"], r["context"])
            key = (r["provider"], r["model"], r["tier"], r["context"], tuple(sorted(r["prices"].items())))
            g = grouped.setdefault(key, {
                "family": family, "model": r["model"], "provider": r["provider"], "maker": maker,
                "tier": r["tier"], "context": r["context"], "regions": [],
                "fields": {f: {"maker": ref[f], "provider": r["prices"][f], "ratio": x} for f, x in fields.items()},
                "since": r["since"], "source": r["source"],
            })
            if r.get("region"):
                g["regions"].append(r["region"])
        differences += grouped.values()

        def price_range(field):
            vals = [(r["prices"][field], r["provider"]) for r in rows
                    if r["tier"] == "standard" and r["context"] in ("all", "short") and field in r["prices"]]
            if not vals:
                return None
            lo, hi = min(vals), max(vals)
            return {"min": lo[0], "min_provider": lo[1], "max": hi[0], "max_provider": hi[1]}

        name = (maker_docs.get(family) or next(iter(maker_docs.values()), None) or fdocs[0])["name"]
        n_diff = len(grouped)
        differs_on = []
        for prov in providers:
            ratios = [v["ratio"] for g in grouped.values() if g["provider"] == prov for v in g["fields"].values()]
            if ratios:
                direction = "cheaper" if max(ratios) < 1 else "pricier" if min(ratios) > 1 else "mixed"
                differs_on.append({"provider": prov, "direction": direction})
        index.append({
            "family": family, "name": name, "vendor": vendor, "maker": maker, "providers": providers,
            "models": sorted({d["model"] for d in fdocs}), "offers": len(rows),
            "input": price_range("input"), "output": price_range("output"), "differences": n_diff,
            "differs_on": differs_on,
            "cells": _matrix_cells(rows, family, providers, primary_regions or {}),
        })
        details[family] = {"family": family, "name": name, "vendor": vendor, "maker": maker,
                           "providers": providers, "rows": rows}

    index.sort(key=lambda x: (-x["differences"], x["family"]))
    differences.sort(key=lambda g: (min(v["ratio"] for v in g["fields"].values()), g["family"]))
    return index, details, differences


def _write_csv(path: Path, columns: list[str], rows: list[dict]) -> None:
    """Spreadsheet-friendly copy. Empty cell = not applicable / not priced."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        w.writeheader()
        w.writerows({c: ("" if r.get(c) is None else r[c]) for c in columns} for r in rows)


def _write(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, separators=(",", ":"), ensure_ascii=False))


def _atom(events: list[dict], config: dict, providers: dict, generated: str) -> str:
    site = config["site"]
    url = site["url"].rstrip("/")
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for e in events:
        groups[(e["date"], e["provider"], e["model"], e["type"])].append(e)
    host, _, path = url.split("//")[-1].partition("/")
    verbs = {"change": "Price change", "added": "New", "removed": "Removed"}
    entries = []
    for (day, prov, model, typ), evs in list(groups.items())[:200]:
        pname = providers.get(prov, {}).get("name", prov)
        title = f"{verbs[typ]}: {evs[0]['name']} on {pname}"
        lines = []
        for e in evs[:20]:
            label = " / ".join(str(v) for v in e["offer"].values())
            if typ == "change":
                diff = ", ".join(
                    f"{k} ${e['old'].get(k, 0):g} → ${v:g}" for k, v in e["new"].items() if e["old"].get(k) != v
                )
                lines.append(f"<li>{escape(label)}: {escape(diff)}</li>")
            else:
                ps = e.get("new") or e.get("old") or {}
                lines.append(f"<li>{escape(label)}: " + escape(", ".join(f"{k} ${v:g}" for k, v in ps.items())) + "</li>")
        link = f"{url}/#/model/{prov}/{model}"
        entries.append(
            f"""  <entry>
    <id>tag:{escape(host)},{day}:{escape(path)}/{prov}/{model}/{typ}</id>
    <title>{escape(title)}</title>
    <updated>{day}T00:00:00Z</updated>
    <link href="{escape(link)}"/>
    <content type="html">{escape('<p>Prices in USD per 1M tokens.</p><ul>' + ''.join(lines) + '</ul>')}</content>
  </entry>"""
        )
    return f"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>{escape(site['title'])}: price changes</title>
  <subtitle>{escape(site['tagline'])}</subtitle>
  <id>{escape(url)}/feed.xml</id>
  <link rel="self" href="{escape(url)}/feed.xml"/>
  <link href="{escape(url)}/#/changes"/>
  <updated>{generated}</updated>
  <author><name>{escape(site['title'])}</name><uri>{escape(site['repo'])}</uri></author>
{chr(10).join(entries)}
</feed>
"""


def build(out: Path, config: dict, models_dir: Path = MODELS_DIR) -> None:
    generated = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    out = out.resolve()
    if out == ROOT or out in ROOT.parents or any((out / marker).exists() for marker in (".git", "pyproject.toml")):
        raise SystemExit(f"refusing to build into {out}: it is not a dedicated output folder")
    if out.exists():
        shutil.rmtree(out)
    api = out / "api" / "v1"
    api.mkdir(parents=True)

    pconf = config["providers"]
    docs = [doc for _, doc in iter_models(models_dir)]
    order = {p: i for i, p in enumerate(pconf)}
    docs.sort(key=lambda d: (order.get(d["provider"], 99), d["model"]))

    # When tracking started per provider (earliest observation), to tell new models from the seed.
    tracking_start: dict[str, str] = {}
    for d in docs:
        for o in d["offers"]:
            for p in o["history"]:
                obs = p.get("observed")
                if not obs:
                    continue  # reconstructed from archives, not seen live
                cur = tracking_start.get(d["provider"])
                tracking_start[d["provider"]] = obs if cur is None or obs < cur else cur
                

    history_start: dict[str, str] = {}
    for d in docs:
        for o in d["offers"]:
            first = o["history"][0]["from"]
            if first < history_start.get(d["provider"], "9"):
                history_start[d["provider"]] = first

    events = derive_events(docs, tracking_start)
    last_change: dict[tuple, str] = {}
    for e in events:
        last_change.setdefault((e["provider"], e["model"]), e["date"])

    by_family: dict[str, list[dict]] = defaultdict(list)
    for d in docs:
        by_family[d["family"]].append(d)

    models_index, prices_flat = [], []
    provider_stats: dict[str, dict] = defaultdict(lambda: {"models": 0, "offers": 0})
    for d in docs:
        primary_region = (pconf.get(d["provider"], {}).get("regions") or [None])[0]
        head = headline_offer(d, primary_region)
        live = [o for o in d["offers"] if _is_open(o)]
        provider_stats[d["provider"]]["models"] += 1
        provider_stats[d["provider"]]["offers"] += len(live)
        row = {
            "provider": d["provider"],
            "model": d["model"],
            "name": d["name"],
            "vendor": d.get("vendor"),
            "family": d["family"],
            "status": d["status"] if live else "retired",
            "offers": len(live),
            "headline": _offer_summary(head) if head else None,
            "last_change": last_change.get((d["provider"], d["model"])),
        }
        models_index.append(row)
        for o in live:
            prices_flat.append({"provider": d["provider"], "model": d["model"], **_offer_summary(o)})
        also_on = [
            {"provider": x["provider"], "model": x["model"]}
            for x in by_family[d["family"]]
            if x is not d
        ]
        _write(api / "models" / d["provider"] / f"{d['model']}.json", {**d, "also_on": also_on})

    providers = []
    for pid, p in pconf.items():
        providers.append(
            {
                "id": pid,
                "name": p["name"],
                "url": p.get("url"),
                "pricing_url": p.get("pricing_url"),
                "source_kind": p.get("kind"),
                "regions": p.get("regions"),
                **provider_stats.get(pid, {"models": 0, "offers": 0}),
                "tracking_since": tracking_start.get(pid),
                "history_since": history_start.get(pid),
            }
        )

    meta = {
        "name": config["site"]["title"],
        "tagline": config["site"]["tagline"],
        "version": __version__,
        "generated_at": generated,
        "repo": config["site"]["repo"],
        "site": config["site"]["url"],
        "units": {"currency": "USD", "per": "1M tokens"},
        "license": {"code": "MIT", "data": "CC-BY-4.0"},
        "counts": {"providers": len(providers), "models": len(models_index), "offers": len(prices_flat),
                   "events": len(events)},
        "endpoints": {
            "providers": "api/v1/providers.json",
            "models": "api/v1/models.json",
            "prices": "api/v1/prices.json",
            "changes": "api/v1/changes.json",
            "model": "api/v1/models/{provider}/{model}.json",
            "all": "api/v1/all.json",
            "feed": "feed.xml",
        },
    }
    primary_regions = {pid: (p.get("regions") or [None])[0] for pid, p in pconf.items()}
    compare_index, compare_details, differences = build_comparisons(docs, order, primary_regions)
    meta["counts"]["compared_models"] = len(compare_index)
    meta["counts"]["differences"] = len(differences)
    meta["endpoints"].update({
        "compare": "api/v1/compare.json",
        "compare_model": "api/v1/compare/{family}.json",
        "differences": "api/v1/differences.json",
    })
    _write(api / "compare.json", compare_index)
    for fam, detail in compare_details.items():
        _write(api / "compare" / f"{fam}.json", detail)
    _write(api / "differences.json", differences)

    _write(api / "index.json", meta)
    _write(api / "providers.json", providers)
    _write(api / "models.json", models_index)
    _write(api / "prices.json", prices_flat)
    _write(api / "changes.json", events)
    _write_csv(api / "prices.csv", ["provider", "model", "tier", "endpoint", "region", "context", *PRICE_FIELDS,
                                    "since", "precision", "source"],
               [{**r, **r["prices"]} for r in prices_flat])
    _write_csv(api / "history.csv", ["provider", "model", "tier", "endpoint", "region", "context", "from", "to",
                                     *PRICE_FIELDS, "precision", "source"],
               [{"provider": d["provider"], "model": d["model"], **{k: o.get(k) for k in ("tier", "endpoint", "region", "context")},
                 "from": p["from"], "to": p["to"], **p["prices"], "precision": p["precision"], "source": p["source"]}
                for d in docs for o in d["offers"] for p in o["history"]])
    _write(api / "all.json", {"meta": meta, "providers": providers, "models": docs})
    (out / "feed.xml").write_text(_atom(events, config, {p["id"]: p for p in providers}, generated))

    for f in SITE_DIR.iterdir():
        if f.is_file():
            shutil.copy2(f, out / f.name)
    (out / ".nojekyll").write_text("")
    print(f"built {len(models_index)} models, {len(prices_flat)} offers, {len(events)} events → {out}")
