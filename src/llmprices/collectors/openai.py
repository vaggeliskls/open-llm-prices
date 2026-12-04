"""OpenAI first-party API prices, parsed from the markdown version of the docs pricing page.

The page has one '### <Tier> pricing data' section per service tier, each with tables
either in short/long-context shape or a simple Input/Output/Cached input shape.
v0.1 covers text-token tiers only (not realtime, image, audio, fine-tuning or tools).
"""

from __future__ import annotations

import re

from ..model import CollectResult, Observation, OfferKey, slugify
from .base import clean_cell, get, http_client, iter_tables, parse_price

PROVIDER = "openai"
SOURCE_URL = "https://developers.openai.com/api/docs/pricing"
MARKDOWN_URL = SOURCE_URL + ".md"

# section heading (lowercased, without ' pricing data') -> tier. Unlisted sections are skipped.
SECTION_TIERS = {
    "standard": "standard",
    "batch": "batch",
    "flex": "flex",
    "fast": "fast",
    "priority": "fast",  # OpenAI renamed Priority processing to Fast in 2026
    "ultrafast": "ultrafast",
    "ultrafast promotion": "ultrafast",  # the price currently charged during a promotion
}

FIELD_WORDS = [
    ("cached input", "cache_read"),
    ("30m write", "cache_write"),
    ("12h write", "cache_write_long"),
    ("input", "input"),
    ("output", "output"),
]


def _column(header: str) -> tuple[str, str] | None:
    h = header.lower()
    context = "all"
    if h.startswith("short context"):
        context, h = "short", h[len("short context") :].strip()
    elif h.startswith("long context"):
        context, h = "long", h[len("long context") :].strip()
    for word, fld in FIELD_WORDS:
        if h == word:
            return context, fld
    return None


def parse(markdown: str) -> tuple[list[Observation], list[str]]:
    lines = markdown.splitlines()
    warnings: list[str] = []
    observations: list[Observation] = []

    threshold = None
    m = re.search(r"Short context:\s*≤\s*(\d+)K", markdown)
    if m:
        threshold = int(m.group(1)) * 1000

    # Map each line to the section heading it sits under.
    section_at: list[str | None] = []
    current = None
    for line in lines:
        hm = re.match(r"^###\s+(.+?)\s+pricing data\s*$", line.strip(), re.I)
        if hm:
            current = hm.group(1).strip().lower()
        elif re.match(r"^#{1,3}\s", line):
            current = None
        elif current and (sm := re.match(r"^####\s+(.+?)\s*$", line.strip())) and sm.group(1).lower() in SECTION_TIERS:
            current = sm.group(1).lower()  # "#### Flex" inside the Batch section
        section_at.append(current)

    seen_tiers = set()
    for start, header, rows in iter_tables(lines):
        section = section_at[start]
        tier = SECTION_TIERS.get(section or "")
        if not tier or not header or header[0].lower() != "model":
            continue
        cols = {i: _column(h) for i, h in enumerate(header)}
        if not any(cols.values()):
            continue
        seen_tiers.add(tier)
        for row in rows:
            name = re.sub(r"\s*\([^)]*\)", "", clean_cell(row[0])).strip()
            if not name:
                continue
            by_context: dict[str, dict[str, float]] = {}
            for i, col in cols.items():
                if col and i < len(row):
                    v = parse_price(row[i])
                    if v is not None:
                        by_context.setdefault(col[0], {})[col[1]] = v
            # A model with no long-context price has one price for every prompt size.
            if "short" in by_context and "long" not in by_context and "all" not in by_context:
                by_context["all"] = by_context.pop("short")
            for context, prices in by_context.items():
                if "input" not in prices and "output" not in prices:
                    continue
                observations.append(
                    Observation(
                        provider=PROVIDER,
                        model=slugify(name),
                        name=name,
                        vendor="openai",
                        key=OfferKey(tier=tier, context=context),
                        prices=prices,
                        context_threshold=threshold if context != "all" else None,
                        source_url=SOURCE_URL,
                    )
                )
    if "standard" not in seen_tiers:
        raise RuntimeError("openai: standard pricing table not found; page layout changed?")
    return observations, warnings


def collect() -> CollectResult:
    with http_client() as client:
        text = get(client, MARKDOWN_URL).text
    observations, warnings = parse(text)
    return CollectResult(PROVIDER, observations, text.encode(), "md", warnings)
