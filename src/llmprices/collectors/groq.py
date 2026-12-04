"""Groq prices, parsed from the markdown version of the supported-models docs page."""

from __future__ import annotations

import re

from ..model import CollectResult, Observation, OfferKey, slugify
from .base import clean_cell, get, http_client, iter_tables

PROVIDER = "groq"
SOURCE_URL = "https://console.groq.com/docs/models"
MARKDOWN_URL = SOURCE_URL + ".md"

VENDORS = {"meta-llama": "meta", "meta-models": "meta", "mistralai": "mistral", "x-ai": "xai", "minimaxai": "minimax"}
_PRICE = re.compile(r"^\$([\d.]+)\s*input\s*\$([\d.]+)\s*output$")
_LINK = re.compile(r"\[(?:!\[[^\]]*\]\([^)]*\))?([^\]]+)\]\(/docs/model/([^)\s]+)\)")


def parse(markdown: str) -> tuple[list[Observation], list[str]]:
    observations: list[Observation] = []
    seen_table = False
    for _, header, rows in iter_tables(markdown.splitlines()):
        heads = [h.lower() for h in header]
        if not heads or heads[0] != "model id" or "price per 1m tokens" not in heads:
            continue
        seen_table = True
        pcol = heads.index("price per 1m tokens")
        for row in rows:
            if len(row) <= pcol:
                continue
            link = _LINK.search(row[0])
            price = _PRICE.match(clean_cell(row[pcol]))
            if not link or not price:
                continue  # audio models, "contact sales" rows
            name, model_id = link.group(1).strip(), link.group(2)
            maker, _, bare = model_id.rpartition("/")
            vendor = VENDORS.get(maker, maker) or None
            observations.append(Observation(
                provider=PROVIDER, model=slugify(bare), name=name, vendor=vendor, family=slugify(bare),
                key=OfferKey(), prices={"input": float(price.group(1)), "output": float(price.group(2))},
                source_url=SOURCE_URL,
            ))
    if not seen_table or not observations:
        raise RuntimeError("groq: models table not found; page layout changed?")
    return observations, []


def collect() -> CollectResult:
    with http_client() as client:
        text = get(client, MARKDOWN_URL).text
    observations, warnings = parse(text)
    return CollectResult(PROVIDER, observations, text.encode(), "md", warnings)
