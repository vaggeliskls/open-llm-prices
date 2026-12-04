from __future__ import annotations

import re

import httpx

from .. import __version__

USER_AGENT = f"open-llm-prices-bot/{__version__} (+https://github.com/vaggeliskls/open-llm-prices)"


def http_client() -> httpx.Client:
    return httpx.Client(
        headers={"User-Agent": USER_AGENT},
        timeout=httpx.Timeout(60.0, connect=15.0),
        follow_redirects=True,
    )


def get(client: httpx.Client, url: str, retries: int = 3) -> httpx.Response:
    last_exc: Exception | None = None
    for _ in range(retries):
        try:
            r = client.get(url)
            r.raise_for_status()
            return r
        except httpx.HTTPError as exc:  # network blip or 5xx: retry
            last_exc = exc
    raise RuntimeError(f"GET {url} failed after {retries} attempts: {last_exc}")


# ---------------------------------------------------------------- markdown helpers

_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_SUP = re.compile(r"<sup>.*?</sup>", re.S)
_TAG = re.compile(r"<[^>]+>")


def clean_cell(text: str) -> str:
    text = _SUP.sub("", text)
    text = _LINK.sub(r"\1", text)
    text = _TAG.sub("", text)
    return re.sub(r"\s+", " ", text).strip()


def parse_price(cell: str) -> float | None:
    """'$0.125 / MTok' -> 0.125 ; '-' or '' -> None"""
    m = re.search(r"\$\s*([\d,]*\.?\d+)", clean_cell(cell))
    return float(m.group(1).replace(",", "")) if m else None


def split_row(line: str) -> list[str]:
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|"):
        line = line[:-1]
    return [c.strip() for c in line.split("|")]


def iter_tables(lines: list[str]):
    """Yield (start_line_index, header_cells, rows) for each markdown table."""
    i = 0
    while i < len(lines):
        if lines[i].lstrip().startswith("|") and i + 1 < len(lines) and re.match(
            r"^\s*\|?\s*:?-{2,}", lines[i + 1]
        ):
            header = [clean_cell(c) for c in split_row(lines[i])]
            rows = []
            j = i + 2
            while j < len(lines) and lines[j].lstrip().startswith("|"):
                rows.append(split_row(lines[j]))
                j += 1
            yield i, header, rows
            i = j
        else:
            i += 1


def html_tables_to_markdown(html: str) -> str:
    """Rewrite every <table> in an HTML page as a markdown table, so page parsers can
    read archived HTML snapshots with the same code as markdown sources."""
    out = []
    for table in re.findall(r"<table.*?</table>", html, re.S | re.I):
        rows = []
        for tr in re.findall(r"<tr.*?</tr>", table, re.S | re.I):
            cells = [clean_cell(c).replace("|", "/") for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", tr, re.S | re.I)]
            if cells:
                rows.append(cells)
        if len(rows) < 2:
            continue
        out.append("| " + " | ".join(rows[0]) + " |")
        out.append("|" + " --- |" * len(rows[0]))
        out += ["| " + " | ".join(r) + " |" for r in rows[1:]]
        out.append("")
    return "\n".join(out)
