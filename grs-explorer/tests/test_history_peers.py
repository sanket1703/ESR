"""Score-drift snapshots, multi-basis peer matching and the pipeline unit-correction flag."""
import json

import pandas as pd
import pytest

import analytics
import history
from conftest import HISTORY_DIR


# ---------------------------------------------------------------- snapshots
def test_store_load_writes_exactly_one_snapshot_per_output(store):
    snaps = history.list_snapshots()
    assert len([s for s in snaps if s["hash"] != "synthetic"]) == 1
    sid = snaps[0]["id"]
    assert history.ensure_snapshot(store) == sid  # same content hash → no duplicate
    assert len(history.list_snapshots()) == len(snaps)
    df = history.load_snapshot(sid)
    assert len(df) == len(store.grs) and set(history.KEEP) <= set(df.columns)


def test_snapshot_dir_is_isolated_in_tests():
    assert str(history.history_dir()) == str(HISTORY_DIR)


def test_drift_needs_two_snapshots(client):
    d = client.get("/api/drift").get_json()
    assert d["ready"] is False and len(d["snapshots"]) == 1


def test_drift_between_releases(client, second_snapshot):
    d = client.get("/api/drift").get_json()
    assert d["ready"] and d["from"]["id"] == second_snapshot["base"] and d["to"]["id"] == second_snapshot["new"]
    s = d["summary"]
    assert s["added"] == 1 and s["removed"] == 1
    assert d["added"][0]["fy"] == "FY2026-27"
    assert [d["removed"][0]["symbol"], d["removed"][0]["fy"]] == second_snapshot["dropped"]
    assert s["changed_5"] == second_snapshot["n_falling"] + second_snapshot["n_rising"]
    assert sum(sum(r.values()) for r in d["transitions"].values()) == s["compared"]
    assert sum(h["count"] for h in d["histogram"]) == s["compared"]
    off_diag = sum(n for a, r in d["transitions"].items() for b, n in r.items() if a != b)
    assert off_diag == s["band_changes"]
    deltas = [abs(m["delta"]) for m in d["movers"]]
    assert deltas == sorted(deltas, reverse=True) and deltas[0] >= 40
    falling = {tuple(k) for k in second_snapshot["falling"]}
    assert all(m["delta"] < 0 for m in d["movers"] if (m["symbol"], m["fy"]) in falling)


def test_drift_explicit_ids_and_errors(client, second_snapshot):
    a, b = second_snapshot["base"], second_snapshot["new"]
    rev = client.get(f"/api/drift?from={b}&to={a}").get_json()
    fwd = client.get(f"/api/drift?from={a}&to={b}").get_json()
    assert rev["summary"]["added"] == fwd["summary"]["removed"]
    assert client.get(f"/api/drift?from={a}&to={a}").status_code == 400
    assert client.get(f"/api/drift?from={a}&to=nope").status_code == 404
    assert client.get("/api/drift?from=../../etc/passwd&to=x").status_code == 404


def test_company_history(client, second_snapshot):
    sym, fy = second_snapshot["falling"][0]
    rows = [r for r in client.get(f"/api/company/{sym}/history").get_json()["snapshots"] if r["fy"] == fy]
    assert len(rows) == 2 and rows[1]["GRS"] == pytest.approx(rows[0]["GRS"] - 40, abs=0.15)


def test_corrupt_snapshot_metadata_is_ignored(second_snapshot):
    bad = HISTORY_DIR / "bad.json"
    bad.write_text("{not json")
    try:
        assert all(s["id"] != "bad" for s in history.list_snapshots())
    finally:
        bad.unlink()


# ---------------------------------------------------------------- peers
@pytest.mark.parametrize("basis", analytics.PEER_BASES)
def test_every_peer_basis(client, store, samples, basis):
    sym = samples["multi_year"]
    p = client.get(f"/api/company/{sym}/peers?basis={basis}&k=5").get_json()
    assert p["basis"] == basis and len(p["peers"]) == 5
    me = store.grs[(store.grs.symbol == sym) & (store.grs.fy == p["fy"])].iloc[0]
    for x in p["peers"]:
        assert x["symbol"] != sym and x["why"] is not None
        assert store.grs[(store.grs.symbol == x["symbol"]) & (store.grs.fy == p["fy"])].iloc[0].sector == me.sector
    dist = [x["distance"] for x in p["peers"]]
    assert dist == sorted(dist)


def test_industry_basis_prefers_closer_nic_codes(client, samples):
    p = client.get(f"/api/company/{samples['multi_year']}/peers?basis=industry&k=8").get_json()
    me = p["company"]["nic_code"]
    levels = [analytics._nic_level(me, x["nic_code"] or "") for x in p["peers"]]
    assert levels == sorted(levels, reverse=True)
    assert levels[0] >= 3


def test_size_basis_is_turnover_order(client, store, samples):
    sym = samples["multi_year"]
    p = client.get(f"/api/company/{sym}/peers?basis=size&k=6").get_json()
    g = store.grs[store.grs.fy == p["fy"]].set_index("symbol").log_turnover
    gaps = [abs(g[x["symbol"]] - g[sym]) for x in p["peers"]]
    assert gaps == sorted(gaps)


def test_invalid_peer_basis(client, samples):
    r = client.get(f"/api/company/{samples['multi_year']}/peers?basis=astrology")
    assert r.status_code == 400 and "basis must be one of" in r.get_json()["error"]


def test_nic_parsing():
    assert analytics._nic("24105") == "24105"
    assert analytics._nic("NIC 2410, 2420") == "2410"
    assert analytics._nic(None) == "" and analytics._nic(float("nan")) == ""
    assert analytics._nic_level("2410", "24105") == 4
    assert analytics._nic_level("2410", "2420") == 2
    assert analytics._nic_level("2410", "") == 0


# ---------------------------------------------------------------- pipeline unit corrections surface as a flag
def test_unit_correction_flag(store, samples, monkeypatch):
    sym = samples["multi_year"]
    fy = store.grs[store.grs.symbol == sym].fy.iloc[-1]
    patched = store.analysis.copy()
    patched["emissions_rescale"] = 1.0
    patched["energy_rescale"] = 1.0
    patched.loc[(patched.symbol == sym) & (patched.fy == fy), "emissions_rescale"] = 1e6
    monkeypatch.setattr(store, "analysis", patched)
    rf = analytics.red_flags(store, sym, fy)
    flag = next(f for f in rf["flags"] if f["title"].startswith("Filed in the wrong unit"))
    assert flag["severity"] == "low" and "1,000,000" in flag["detail"] and "too small" in flag["detail"]


def test_no_unit_correction_flag_before_pipeline_rerun(store, samples):
    # until 03_kpi_panel.py is re-run the columns don't exist; the flag must simply not appear
    sym = samples["multi_year"]
    fy = store.grs[store.grs.symbol == sym].fy.iloc[-1]
    if "emissions_rescale" in store.analysis.columns:
        pytest.skip("pipeline already re-run with the reconciliation")
    assert not any(f["title"].startswith("Filed in the wrong unit") for f in analytics.red_flags(store, sym, fy)["flags"])
