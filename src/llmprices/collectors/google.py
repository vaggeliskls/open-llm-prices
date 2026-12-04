"""Google Gemini Developer API prices, parsed from the markdown version of the pricing docs.

The page has one section per model, a tab per service tier, and a feature table in each tab.
Only plain per-token text prices are read. Cells in any other shape (audio-only models, per-image
prices) are left out instead of being interpreted."""

from __future__ import annotations

import re

from ..model import CollectResult, Observation, OfferKey
from .base import get, http_client

PROVIDER = "google"
SOURCE_URL = "https://ai.google.dev/gemini-api/docs/pricing"
MARKDOWN_URL = SOURCE_URL + ".md.txt"

TABS = {"standard": "standard", "batch": "batch", "flex": "flex", "priority": "priority"}
_NUM = r"\$([\d,]*\.?\d+)"
_TIERED = re.compile(rf"^{_NUM}, prompts <= (\d+)k tokens {_NUM}, prompts > \d+k")
# "$4.00", "$0.30 (text / image / video) ...", "$0.75 through December 31, 2026. $1.50 starting ..."
_SINGLE = re.compile(rf"^{_NUM}(?: \(([^)]*)\))?(?=$| through | \$| Implicit| \\\\)")


def _cell(text: str) -> dict | None:
    """Price cell -> {'all': x} or {'short': x, 'long': y, 'threshold': n}; None if not a plain text-token price."""
    text = re.sub(r"\{%.*?%\}", "", text)
    text = re.sub(r"^\*Same as Standard\*\s*", "", re.sub(r"\s+", " ", text).strip())
    m = _TIERED.match(text)
    if m:
        return {"short": float(m.group(1)), "long": float(m.group(3)), "threshold": int(m.group(2)) * 1000}
    m = _SINGLE.match(text)
    if m and (m.group(2) is None or "text" in m.group(2).lower()):
        return {"all": float(m.group(1).replace(",", ""))}
    return None


def _rows(table: str):
    for chunk in re.split(r"(?m)^\s*---\s*$", table):
        cells = [c.strip() for c in re.split(r"(?m)^\s*\* ", chunk)[1:]]
        if len(cells) >= 3:
            yield cells[0].lower(), cells[-1]


def parse(markdown: str) -> tuple[list[Observation], list[str]]:
    observations: list[Observation] = []
    sections = re.split(r"(?m)^## ", markdown)[1:]
    for section in sections:
        heading = section.split("\n", 1)[0]
        sid = re.search(r'\{% id="([^"]+)" %\}', heading)
        if not sid:
            continue
        name = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading.split("{%")[0])
        name = re.sub(r"[^\x20-\x7e]", "", name).strip()
        for tab in re.split(r'\{% tab title="', section)[1:]:
            tier = TABS.get(tab.split('"', 1)[0].lower())
            if not tier:
                continue
            fields: dict[str, dict] = {}
            for table in re.findall(r"\{% table %\}(.*?)\{% /table %\}", tab, re.S):
                for feature, paid in _rows(table):
                    field = ("input" if feature == "input price" or feature.startswith("input price (text") else
                             "output" if feature.startswith("output price") else
                             "cache_read" if feature == "context caching price" else None)
                    if field and field not in fields and (parsed := _cell(paid)):
                        fields[field] = parsed
            if "input" not in fields or "output" not in fields:
                continue
            tiered = "short" in fields["input"]
            for context in (("short", "long") if tiered else ("all",)):
                prices = {}
                for field, parsed in fields.items():
                    v = parsed.get(context, parsed.get("all"))
                    if v is not None:
                        prices[field] = v
                if "input" in prices and "output" in prices:
                    observations.append(Observation(
                        provider=PROVIDER, model=sid.group(1), name=name, vendor="google",
                        key=OfferKey(tier=tier, context=context), prices=prices,
                        context_threshold=fields["input"].get("threshold") if tiered else None,
                        source_url=f"{SOURCE_URL}#{sid.group(1)}",
                    ))
    if len(observations) < 5:
        raise RuntimeError("google: model price tables not found; page layout changed?")
    return observations, []


def collect() -> CollectResult:
    with http_client() as client:
        text = get(client, MARKDOWN_URL).text
    observations, warnings = parse(text)
    return CollectResult(PROVIDER, observations, text.encode(), "md", warnings)
