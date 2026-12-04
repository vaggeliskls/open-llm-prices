"""Anthropic first-party API prices, parsed from the markdown version of the docs pricing page."""

from __future__ import annotations

import re

from ..model import CollectResult, Observation, OfferKey, canonical_claude, slugify
from .base import clean_cell, get, http_client, iter_tables, parse_price

PROVIDER = "anthropic"
SOURCE_URL = "https://platform.claude.com/docs/en/about-claude/pricing"
MARKDOWN_URL = SOURCE_URL + ".md"

# header text (lowercased, prefix match) -> price field. Older page versions had a single
# "Cache Writes" column and no 1h column; only input and output are required.
STANDARD_COLUMNS = {
    "base input": "input",
    "5m cache write": "cache_write",
    "cache write": "cache_write",
    "1h cache write": "cache_write_long",
    "cache hits": "cache_read",
    "output": "output",
}
BATCH_COLUMNS = {"batch input": "input", "batch output": "output"}
REQUIRED = {"input", "output"}


def _parse_name(raw: str) -> tuple[str, str, str, int | None]:
    """Returns (display name, status, context, context_threshold)."""
    text = clean_cell(raw)
    status, context, threshold = "active", "all", None
    # Notes come in parentheses after the name and may nest:
    # "Claude Opus 4.1 (retired, except on Claude Models on Google Cloud (Google managed) and Bedrock)"
    name, _, notes = text.partition(" (")
    notes = notes.lower()
    if "retired" in notes:
        status = "retired"
    elif "limited" in notes:
        status = "limited"
    m = re.search(r"(up to|over)\s+([\d,]+)\s+tokens", notes)
    if m:
        context = "short" if m.group(1) == "up to" else "long"
        threshold = int(m.group(2).replace(",", ""))
    return name.strip(), status, context, threshold


def _map_columns(header: list[str], mapping: dict[str, str]) -> dict[int, str] | None:
    cols = {}
    for idx, h in enumerate(header):
        hl = h.lower()
        for prefix, fld in mapping.items():
            if hl.startswith(prefix):
                cols[idx] = fld
                break
    return cols if REQUIRED <= set(cols.values()) else None


def parse(markdown: str) -> tuple[list[Observation], list[str]]:
    lines = markdown.splitlines()
    warnings: list[str] = []
    # A document can hold several matching tables (the pricing page, feature pages that repeat
    # part of it). Per tier, use the one listing the most models.
    best: dict[str, list[Observation]] = {}

    for _, header, rows in iter_tables(lines):
        if not header or header[0].lower() != "model":
            continue
        for tier, mapping in (("standard", STANDARD_COLUMNS), ("batch", BATCH_COLUMNS)):
            cols = _map_columns(header, mapping)
            if cols is None:
                continue
            found: list[Observation] = []
            for row in rows:
                if len(row) < len(header):
                    continue
                # A dated pair of rows announces a scheduled change: "<Model> through <date>" is the
                # price in effect, "<Model> starting <date>" is not charged yet (and may never be).
                label = clean_cell(row[0])
                if re.search(r"\bstarting\s+[A-Z][a-z]+ \d{1,2}, \d{4}", label):
                    continue
                label = re.sub(r"\s+through\s+[A-Z][a-z]+ \d{1,2}, \d{4}", "", label)
                name, status, context, threshold = _parse_name(label)
                prices = {}
                for idx, fld in cols.items():
                    v = parse_price(row[idx])
                    if v is not None:
                        prices[fld] = v
                if "input" not in prices or "output" not in prices:
                    continue
                found.append(
                    Observation(
                        provider=PROVIDER,
                        model=canonical_claude(slugify(name)),
                        name=name,
                        vendor="anthropic",
                        status=status,
                        key=OfferKey(tier=tier, context=context),
                        prices=prices,
                        context_threshold=threshold,
                        source_url=SOURCE_URL + ("#batch-processing" if tier == "batch" else "#model-pricing"),
                    )
                )
            if len({o.model for o in found}) > len({o.model for o in best.get(tier, [])}):
                best[tier] = found
            break  # a table is either the standard or the batch table
    if not best.get("standard"):
        raise RuntimeError("anthropic: model pricing table not found; page layout changed?")
    if not best.get("batch"):
        warnings.append("anthropic: batch pricing table not found")
    return best["standard"] + best.get("batch", []), warnings


def collect() -> CollectResult:
    with http_client() as client:
        text = get(client, MARKDOWN_URL).text
    observations, warnings = parse(text)
    return CollectResult(PROVIDER, observations, text.encode(), "md", warnings)
