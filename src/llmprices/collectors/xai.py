"""xAI API prices, parsed from the markdown version of the models docs page."""

from __future__ import annotations

import re

from ..model import CollectResult, Observation, OfferKey, slugify
from .base import clean_cell, get, http_client, iter_tables, parse_price

PROVIDER = "xai"
SOURCE_URL = "https://docs.x.ai/docs/models"
MARKDOWN_URL = SOURCE_URL + ".md"

COLUMNS = {"input": "input", "cached input": "cache_read", "output": "output"}


def _context(notes: str) -> tuple[str, int | None] | None:
    """'< 200k prompt tokens' -> ('short', 200000). None when the note is not understood."""
    if not notes:
        return "all", None
    m = re.fullmatch(r"\s*(<|≥|>=)\s*([\d.]+)\s*([kKmM])\s+prompt tokens\s*", notes)
    if not m:
        return None
    size = int(float(m.group(2)) * (1_000 if m.group(3).lower() == "k" else 1_000_000))
    return ("short" if m.group(1) == "<" else "long"), size


def parse(markdown: str) -> tuple[list[Observation], list[str]]:
    warnings: list[str] = []
    observations: list[Observation] = []
    for _, header, rows in iter_tables(markdown.splitlines()):
        cols = {}
        for i, h in enumerate(header):
            key = re.sub(r"\s*/\s*1m tokens", "", h.lower()).strip()
            if key in COLUMNS:
                cols[i] = COLUMNS[key]
        if not header or header[0].lower() != "model" or not {"input", "output"} <= set(cols.values()):
            continue
        for row in rows:
            if len(row) < len(header):
                continue
            label = clean_cell(row[0])
            name, _, notes = label.partition(" (")
            ctx = _context(notes.rstrip(")"))
            if ctx is None:
                warnings.append(f"xai: row not understood, skipped: {label}")
                continue
            prices = {f: v for i, f in cols.items() if (v := parse_price(row[i])) is not None}
            if "input" not in prices or "output" not in prices:
                continue
            observations.append(Observation(
                provider=PROVIDER, model=slugify(name), name=name.strip(), vendor="xai",
                key=OfferKey(context=ctx[0]), prices=prices, context_threshold=ctx[1], source_url=SOURCE_URL,
            ))
    if not observations:
        raise RuntimeError("xai: text pricing table not found; page layout changed?")
    return observations, warnings


def collect() -> CollectResult:
    with http_client() as client:
        text = get(client, MARKDOWN_URL).text
    observations, warnings = parse(text)
    return CollectResult(PROVIDER, observations, text.encode(), "md", warnings)
