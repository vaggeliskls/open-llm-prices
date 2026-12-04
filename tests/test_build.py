import json
from datetime import date

from llmprices.build import build
from llmprices.model import Observation, OfferKey
from llmprices.store import apply_observations

CONFIG = {
    "site": {"title": "T", "tagline": "t", "url": "https://example.github.io/x", "repo": "https://github.com/o/x"},
    "providers": {"p": {"name": "P", "regions": ["r1"]}, "q": {"name": "Q"}},
}


def o(provider, model, key, prices):
    return Observation(provider=provider, model=model, name=model, key=key, prices=prices, source_url="https://s")


def test_build_outputs(tmp_path):
    data = tmp_path / "models"
    apply_observations("p", [
        o("p", "m", OfferKey("standard", "regional", "r1"), {"input": 1.1, "output": 2.2}),
        o("p", "m", OfferKey("standard", "global", "r1"), {"input": 1.0, "output": 2.0}),
        o("p", "m", OfferKey("batch", "global", "r1"), {"input": 0.5, "output": 1.0}),
    ], date(2026, 1, 1), models_dir=data)
    apply_observations("q", [o("q", "m", OfferKey(), {"input": 1.0, "output": 2.0})], date(2026, 1, 1), models_dir=data)
    apply_observations("q", [o("q", "m", OfferKey(), {"input": 0.8, "output": 2.0})], date(2026, 2, 1), models_dir=data)

    out = tmp_path / "dist"
    build(out, CONFIG, models_dir=data)
    api = out / "api" / "v1"
    models = json.loads((api / "models.json").read_text())
    pm = next(m for m in models if m["provider"] == "p")
    assert pm["headline"]["endpoint"] == "global" and pm["headline"]["tier"] == "standard"
    assert pm["offers"] == 3
    detail = json.loads((api / "models" / "p" / "m.json").read_text())
    assert detail["also_on"] == [{"provider": "q", "model": "m"}]
    changes = json.loads((api / "changes.json").read_text())
    assert [c["type"] for c in changes] == ["change"]  # the seed is not reported as "added"
    assert changes[0]["old"]["input"] == 1.0 and changes[0]["new"]["input"] == 0.8
    feed = (out / "feed.xml").read_text()
    assert "Price change: m on Q" in feed
    assert (out / "index.html").exists() and (out / ".nojekyll").exists()
