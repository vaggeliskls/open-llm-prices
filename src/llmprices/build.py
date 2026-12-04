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

import json
import shutil
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape

from . import __version__
from .model import CONTEXTS, TIERS, OfferKey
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
                if prev is not None and prev["to"] == p["from"]:
                    events.append({**base, "type": "change", "date": p["from"], "offer": key,
                                   "old": prev["prices"], "new": p["prices"], "precision": p["precision"],
                                   "source": p["source"]})
                elif prev is not None or p.get("observed", p["from"]) > tracking_start[doc["provider"]]:
                    events.append({**base, "type": "added", "date": p["from"], "offer": key,
                                   "new": p["prices"], "precision": p["precision"], "source": p["source"]})
            last = hist[-1] if hist else None
            if last and last["to"] is not None:
                events.append({**base, "type": "removed", "date": last["to"], "offer": key, "old": last["prices"]})
    events.sort(key=lambda e: (e["date"], e["provider"], e["model"]), reverse=True)
    return events


def _write(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, separators=(",", ":"), ensure_ascii=False))


def _atom(events: list[dict], config: dict, providers: dict, generated: str) -> str:
    site = config["site"]
    url = site["url"].rstrip("/")
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for e in events:
        groups[(e["date"], e["provider"], e["model"], e["type"])].append(e)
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
    <id>tag:{escape(url.split('//')[-1])},{day}:{prov}/{model}/{typ}</id>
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
{chr(10).join(entries)}
</feed>
"""


def build(out: Path, config: dict, models_dir: Path = MODELS_DIR) -> None:
    generated = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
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
                obs = p.get("observed", p["from"])
                cur = tracking_start.get(d["provider"])
                tracking_start[d["provider"]] = obs if cur is None or obs < cur else cur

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
    _write(api / "index.json", meta)
    _write(api / "providers.json", providers)
    _write(api / "models.json", models_index)
    _write(api / "prices.json", prices_flat)
    _write(api / "changes.json", events)
    _write(api / "all.json", {"meta": meta, "providers": providers, "models": docs})
    (out / "feed.xml").write_text(_atom(events, config, {p["id"]: p for p in providers}, generated))

    for f in SITE_DIR.iterdir():
        if f.is_file():
            shutil.copy2(f, out / f.name)
    (out / ".nojekyll").write_text("")
    print(f"built {len(models_index)} models, {len(prices_flat)} offers, {len(events)} events → {out}")
