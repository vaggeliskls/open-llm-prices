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


def test_comparisons_flag_only_true_differences(tmp_path):
    from llmprices.build import build_comparisons
    from llmprices.store import iter_models

    data = tmp_path / "models"

    def ob(provider, model, key, prices):
        return Observation(provider=provider, model=model, name=model, key=key, prices=prices,
                           source_url="https://s", vendor="maker")

    apply_observations("maker", [ob("maker", "x", OfferKey(), {"input": 5.0, "output": 30.0}),
                                 ob("maker", "y", OfferKey(), {"input": 1.0, "output": 2.0})],
                       date(2026, 1, 1), models_dir=data)
    apply_observations("cloud", [
        ob("cloud", "x", OfferKey("standard", "global", "r1"), {"input": 4.0, "output": 20.0}),    # real difference
        ob("cloud", "x", OfferKey("standard", "regional", "r1"), {"input": 5.5, "output": 33.0}),  # regional premium
        ob("cloud", "y", OfferKey("standard", "global", "r1"), {"input": 1.0, "output": 2.0}),     # same price
        ob("cloud", "y-0513", OfferKey("standard", "global", "r1"), {"input": 3.0, "output": 6.0}),  # other version
    ], date(2026, 1, 1), models_dir=data)
    docs = [d for _, d in iter_models(data)]
    index, details, diffs = build_comparisons(docs, {"maker": 0, "cloud": 1})

    assert [(g["model"], g["provider"]) for g in diffs] == [("x", "cloud")]
    assert diffs[0]["fields"]["output"]["ratio"] == round(20 / 30, 4)
    by_fam = {c["family"]: c for c in index}
    assert by_fam["x"]["differs_on"] == [{"provider": "cloud", "direction": "cheaper"}]
    assert by_fam["y"]["differences"] == 0  # y-0513 shares the family but is never flagged
    regional = next(r for r in details["x"]["rows"] if r.get("endpoint") == "regional")
    assert regional["vs_maker"]["input"] == 1.1


def test_events_removed_then_returned_and_backfill(tmp_path):
    from llmprices.build import derive_events

    def period(frm, to, prices, precision="observed", observed=True):
        p = {"from": frm, "to": to, "precision": precision, "source": "https://s", "prices": prices}
        if observed:
            p["observed"] = frm
        return p

    a, b = {"input": 1.0}, {"input": 2.0}
    doc = {"provider": "p", "model": "m", "name": "M", "offers": [
        {"tier": "standard", "history": [
            period("2025-01-01", "2025-06-01", a, "first_seen", observed=False),  # archive start: no event
            period("2025-06-01", "2026-01-01", b, "backfill", observed=False),    # change
            period("2026-01-01", "2026-02-01", b, "first_seen"),                  # same price, same day: no event
            period("2026-03-01", None, b),                                        # removed 02-01, back 03-01
        ]},
        {"tier": "batch", "history": [period("2025-09-01", None, a, "backfill", observed=False)]},  # appeared later
    ]}
    events = derive_events([doc], {"p": "2026-01-01"})
    got = sorted((e["date"], e["type"], e["offer"]["tier"]) for e in events)
    assert got == [("2025-06-01", "change", "standard"), ("2025-09-01", "added", "batch"),
                   ("2026-02-01", "removed", "standard"), ("2026-03-01", "added", "standard")]


def test_build_refuses_to_delete_the_repo(tmp_path):
    import pytest
    (tmp_path / "pyproject.toml").write_text("")
    with pytest.raises(SystemExit):
        build(tmp_path, CONFIG, models_dir=tmp_path / "models")
