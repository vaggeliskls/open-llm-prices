"""History merge rules: the heart of the project."""

from datetime import date

import pytest

from llmprices.model import Observation, OfferKey
from llmprices.store import CollectorAnomaly, apply_observations, iter_models, validate_all


def obs(model="m1", prices=None, key=OfferKey(), eff=None):
    return Observation(provider="p", model=model, name=model.upper(), key=key,
                       prices=prices or {"input": 1.0, "output": 2.0}, source_url="https://example.com",
                       effective_from=eff)


def history(tmp_path, model="m1", key=OfferKey()):
    docs = {d["model"]: d for _, d in iter_models(tmp_path)}
    offer = next(o for o in docs[model]["offers"] if OfferKey.from_dict(o) == key)
    return offer["history"]


def test_first_collection_marks_first_seen(tmp_path):
    r = apply_observations("p", [obs()], date(2026, 1, 1), models_dir=tmp_path)
    assert len(r.added) == 1
    [p] = history(tmp_path)
    assert p == {"from": "2026-01-01", "to": None, "precision": "first_seen", "observed": "2026-01-01",
                 "source": "https://example.com", "prices": {"input": 1.0, "output": 2.0}}
    assert validate_all(tmp_path) == []


def test_unchanged_prices_write_nothing(tmp_path):
    apply_observations("p", [obs()], date(2026, 1, 1), models_dir=tmp_path)
    before = (tmp_path / "p" / "m1.yaml").read_text()
    r = apply_observations("p", [obs()], date(2026, 1, 2), models_dir=tmp_path)
    assert not r.has_changes
    assert (tmp_path / "p" / "m1.yaml").read_text() == before


def test_price_change_closes_period(tmp_path):
    apply_observations("p", [obs()], date(2026, 1, 1), models_dir=tmp_path)
    r = apply_observations("p", [obs(prices={"input": 0.5, "output": 2.0})], date(2026, 2, 1), models_dir=tmp_path)
    assert len(r.changed) == 1
    old, new = history(tmp_path)
    assert old["to"] == "2026-02-01" and new["from"] == "2026-02-01"
    assert new["precision"] == "observed" and new["to"] is None
    assert validate_all(tmp_path) == []


def test_official_effective_date_is_used(tmp_path):
    apply_observations("p", [obs(eff=date(2025, 6, 1))], date(2026, 1, 1), models_dir=tmp_path)
    apply_observations("p", [obs(prices={"input": 3.0, "output": 4.0}, eff=date(2026, 1, 20))],
                       date(2026, 2, 1), models_dir=tmp_path)
    old, new = history(tmp_path)
    assert old["from"] == "2025-06-01" and old["precision"] == "official"
    assert old["to"] == "2026-01-20" and new["from"] == "2026-01-20" and new["precision"] == "official"


def test_new_model_after_seed_is_observed(tmp_path):
    apply_observations("p", [obs()], date(2026, 1, 1), models_dir=tmp_path)
    apply_observations("p", [obs(), obs("m2")], date(2026, 1, 5), models_dir=tmp_path)
    [p] = history(tmp_path, "m2")
    assert p["precision"] == "observed" and p["from"] == "2026-01-05"


def test_removed_offer_is_closed_and_can_return(tmp_path):
    many = [obs(f"m{i}") for i in range(10)]
    apply_observations("p", many, date(2026, 1, 1), models_dir=tmp_path)
    r = apply_observations("p", many[1:], date(2026, 1, 2), models_dir=tmp_path)
    assert r.removed == ["m0 [standard / all]"]
    assert history(tmp_path, "m0")[-1]["to"] == "2026-01-02"
    apply_observations("p", many, date(2026, 1, 9), models_dir=tmp_path)
    first, back = history(tmp_path, "m0")
    assert back["from"] == "2026-01-09" and back["to"] is None
    assert validate_all(tmp_path) == []


def test_mass_disappearance_is_refused(tmp_path):
    many = [obs(f"m{i}") for i in range(10)]
    apply_observations("p", many, date(2026, 1, 1), models_dir=tmp_path)
    with pytest.raises(CollectorAnomaly):
        apply_observations("p", many[:5], date(2026, 1, 2), models_dir=tmp_path)
    assert all(h[-1]["to"] is None for h in (history(tmp_path, f"m{i}") for i in range(10)))


def test_suspicious_move_is_flagged(tmp_path):
    apply_observations("p", [obs()], date(2026, 1, 1), models_dir=tmp_path)
    r = apply_observations("p", [obs(prices={"input": 10.0, "output": 2.0})], date(2026, 1, 2), models_dir=tmp_path)
    assert r.suspicious


def test_validation_catches_overlap(tmp_path):
    apply_observations("p", [obs()], date(2026, 1, 1), models_dir=tmp_path)
    apply_observations("p", [obs(prices={"input": 2.0, "output": 2.0})], date(2026, 2, 1), models_dir=tmp_path)
    path = tmp_path / "p" / "m1.yaml"
    path.write_text(path.read_text().replace("to: '2026-02-01'", "to: '2026-03-01'"))
    assert any("overlaps" in e for e in validate_all(tmp_path))


def test_future_effective_date_never_opens_a_future_period(tmp_path):
    apply_observations("p", [obs()], date(2026, 12, 1), models_dir=tmp_path)
    apply_observations("p", [obs(prices={"input": 9.0, "output": 9.0}, eff=date(2027, 1, 1))],
                       date(2026, 12, 2), models_dir=tmp_path)
    old, new = history(tmp_path)
    assert new["from"] == "2026-12-02" and new["precision"] == "observed"
    many = [obs(f"x{i}") for i in range(10)]
    apply_observations("p", many, date(2026, 12, 3), models_dir=tmp_path, allow_mass_removal=True)
    assert history(tmp_path)[-1]["to"] == "2026-12-03"
    assert validate_all(tmp_path) == []


def test_threshold_name_and_status_are_refreshed(tmp_path):
    a = obs(); a.context_threshold = 200_000
    apply_observations("p", [a], date(2026, 1, 1), models_dir=tmp_path)
    b = obs(); b.context_threshold = 272_000; b.name = "New Name"; b.status = "retired"
    r = apply_observations("p", [b], date(2026, 1, 2), models_dir=tmp_path)
    doc = next(d for _, d in iter_models(tmp_path))
    assert doc["offers"][0]["context_threshold"] == 272_000 and doc["name"] == "New Name" and doc["status"] == "retired"
    assert r.has_changes and len(history(tmp_path)) == 1  # reported, but no new price period


def test_validation_rejects_bad_source_and_nan(tmp_path):
    apply_observations("p", [obs()], date(2026, 1, 1), models_dir=tmp_path)
    path = tmp_path / "p" / "m1.yaml"
    path.write_text(path.read_text().replace("https://example.com", "javascript:alert(1)").replace("input: 1.0", "input: .nan"))
    errors = validate_all(tmp_path)
    assert any("http(s) source" in e for e in errors) and any("input must be" in e for e in errors)
