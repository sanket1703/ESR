"""Correctness of the product analytics: invariants that must hold for the numbers to be trusted,
plus validation of every new endpoint."""
import json
import math

import numpy as np
import pytest

import analytics


def get(client, url, status=200):
    r = client.get(url)
    assert r.status_code == status, r.get_data(as_text=True)[:300]
    return json.loads(r.get_data(as_text=True), parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)))


def post(client, url, body, status=200):
    r = client.post(url, json=body)
    assert r.status_code == status, r.get_data(as_text=True)[:300]
    return r.get_json()


@pytest.fixture(scope="module")
def sample_filings(store):
    """30 filings spread across years, bands and sectors (deterministic)."""
    return store.grs.sample(30, random_state=7)[["symbol", "fy"]].values.tolist()


# ---------------------------------------------------------------- score reconstruction
def test_grs_definition_reproduces_published_scores(store, sample_filings):
    for sym, fy in sample_filings:
        row = store.grs[(store.grs.symbol == sym) & (store.grs.fy == fy)].iloc[0]
        assert abs(analytics._grs_from_prob(store, sym, fy, row.GRS_prob) - row.GRS) <= 0.2, (sym, fy)


def test_model_contributions_match_stored_shap(store, sample_filings):
    for sym, fy in sample_filings[:10]:
        x = store.grs[(store.grs.symbol == sym) & (store.grs.fy == fy)][store.features]
        c = analytics._contribs(store, x)[0, :-1]
        s = store.shap[(store.shap.symbol == sym) & (store.shap.fy == fy)][store.features].astype(float).values[0]
        assert np.allclose(c, s, atol=1e-5)


# ---------------------------------------------------------------- company payload
def test_company_payload_has_new_sections(client, samples):
    d = get(client, f"/api/company/{samples['multi_year']}")
    for k in ("red_flags", "waterfall", "pillar_history", "yoy", "focus_fy", "pillars"):
        assert k in d
    assert d["focus_fy"] == d["latest_fy"]
    assert d["pillars"] == list(analytics.PILLARS)
    assert len(d["yoy"]) == len(d["fys"]) - 1
    assert [p["fy"] for p in d["pillar_history"]] == d["fys"]


def test_focus_year_changes_the_analysed_filing(client, samples):
    sym = samples["multi_year"]
    full = get(client, f"/api/company/{sym}")
    early = full["fys"][0]
    d = get(client, f"/api/company/{sym}?fy={early}")
    assert d["focus_fy"] == early and d["latest_fy"] == full["latest_fy"]
    assert d["history"] == full["history"]  # the trend is unchanged
    assert d["sector_distribution"]["fy"] == early
    assert d["sector_distribution"]["company_score"] == round(next(h["GRS"] for h in d["history"] if h["fy"] == early), 1)


def test_unknown_focus_year_is_404(client, samples):
    r = client.get(f"/api/company/{samples['multi_year']}?fy=FY1999-00")
    assert r.status_code == 404 and "no filing for FY1999-00" in r.get_json()["error"]


def test_waterfall_adds_up(client, store, sample_filings):
    for sym, fy in sample_filings[:10]:
        w = get(client, f"/api/company/{sym}?fy={fy}")["waterfall"]
        assert math.isclose(w["base"] + sum(s["shap"] for s in w["steps"]), w["final"], abs_tol=2e-3)
        assert math.isclose(1 / (1 + math.exp(-w["final"])), w["model_probability"], abs_tol=1e-3)


def test_pillar_history_sums_to_total_shap(store, sample_filings):
    for sym, fy in sample_filings[:10]:
        h = next(p for p in analytics.pillar_history(store, sym) if p["fy"] == fy)
        total = store.shap[(store.shap.symbol == sym) & (store.shap.fy == fy)][store.features].astype(float).values.sum()
        assert math.isclose(sum(h[p] for p in analytics.PILLARS), total, abs_tol=1e-3)


def test_yoy_attribution_is_consistent(store, samples):
    for p in analytics.yoy_changes(store, samples["multi_year"]):
        assert math.isclose(p["delta_grs"], p["grs_to"] - p["grs_from"], abs_tol=0.11)
        movers = {m["feature"] for m in p["movers"]}
        assert len(movers) == len(p["movers"])
        assert abs(p["movers"][0]["delta_shap"]) >= abs(p["movers"][-1]["delta_shap"])


def test_single_filing_company_has_no_yoy(store, samples):
    assert analytics.yoy_changes(store, samples["single_year"]) == []


# ---------------------------------------------------------------- red flags
def test_red_flags_are_sorted_and_counted(client, sample_filings):
    order = ["high", "medium", "low", "info"]
    for sym, fy in sample_filings[:15]:
        rf = get(client, f"/api/company/{sym}?fy={fy}")["red_flags"]
        sev = [order.index(f["severity"]) for f in rf["flags"]]
        assert sev == sorted(sev)
        assert sum(rf["counts"].values()) == len(rf["flags"])
        assert all(f["title"] and f["detail"] for f in rf["flags"])


def test_contradicted_claims_raise_a_high_flag(client, samples):
    if not samples["contradicted"]:
        pytest.skip("no contradicted claims in dataset")
    rf = get(client, f"/api/company/{samples['contradicted']}")["red_flags"]
    assert any(f["title"].startswith("Claims contradicted") and f["severity"] == "high" for f in rf["flags"])


def test_mis_scaled_emissions_are_flagged(store, client):
    ratio = analytics._scale_outliers(store)
    scored = set(map(tuple, store.grs[["symbol", "fy"]].values))  # the KPI panel also covers unscored filings
    ratio = ratio[[k in scored for k in ratio.index]]
    (sym, fy) = ratio[ratio.abs() >= 3].index[0]
    rf = get(client, f"/api/company/{sym}?fy={fy}")["red_flags"]
    assert any(f["title"] == "Emission figures look mis-scaled" for f in rf["flags"])
    (sym, fy) = ratio[ratio.abs() < 0.5].index[0]
    rf = get(client, f"/api/company/{sym}?fy={fy}")["red_flags"]
    assert "Emission magnitudes plausible for the sector" in rf["passed"]


# ---------------------------------------------------------------- performance / peers / claims
def test_performance(client, samples):
    sym = samples["multi_year"]
    p = get(client, f"/api/company/{sym}/performance")
    assert p["fys"] == get(client, f"/api/company/{sym}")["fys"]
    for series in p["absolute"] + p["relative"]:
        assert len(series["values"]) == len(p["fys"])
    for r in p["restatements"]:
        assert math.isclose(r["change_pct"], (r["restated"] / r["originally_filed"] - 1) * 100, abs_tol=0.15)
    get(client, "/api/company/NOPE/performance", 404)


def test_peers(client, store, samples):
    sym = samples["multi_year"]
    p = get(client, f"/api/company/{sym}/peers?k=4")
    assert len(p["peers"]) == 4 and p["company"]["symbol"] == sym
    assert sym not in {x["symbol"] for x in p["peers"]}
    me = store.grs[(store.grs.symbol == sym) & (store.grs.fy == p["fy"])].iloc[0]
    for x in p["peers"]:
        peer = store.grs[(store.grs.symbol == x["symbol"]) & (store.grs.fy == p["fy"])].iloc[0]
        assert peer.sector == me.sector
        assert all(v is None or 0 <= v <= 100 for v in x["risk_profile"].values())
    assert len(get(client, f"/api/company/{sym}/peers?k=999")["peers"]) <= 15
    assert len(get(client, f"/api/company/{sym}/peers?k=-3")["peers"]) == 1


def test_claims_explorer(client, store, samples):
    sym = samples["multi_year"]
    full = get(client, f"/api/company/{sym}")
    first, last = full["fys"][0], full["fys"][-1]
    d = get(client, f"/api/company/{sym}/claims?fy={last}")
    assert d["total"] == len(d["claims"]) > 0
    for c in d["claims"]:
        assert "".join(t for t, _ in c["segments"]) == c["text"]  # highlighting never alters the text
        assert c["boilerplate"] == (c["n_firms"] >= 6)
        assert all(k in (None, "hedge", "puffery", "aspiration") for _, k in c["segments"])
    assert d["summary"]["carried_over"] == sum(c["carried_over"] for c in d["claims"])
    oldest = get(client, f"/api/company/{sym}/claims?fy={first}")
    assert oldest["previous_fy"] is None and not any(c["carried_over"] for c in oldest["claims"])


# ---------------------------------------------------------------- what-if
def test_simulate_without_changes_returns_published_score(client, sample_filings):
    for sym, fy in sample_filings:
        r = post(client, "/api/simulate", {"symbol": sym, "fy": fy, "overrides": {}})
        assert r["after"]["GRS"] == r["before"]["GRS"] and r["delta_grs"] == 0


def test_simulate_setting_current_values_changes_nothing(client, store, sample_filings):
    sym, fy = sample_filings[0]
    row = store.grs[(store.grs.symbol == sym) & (store.grs.fy == fy)].iloc[0]
    cur = {f: float(row[f]) for f in ("hedge_density", "specificity_index") if not np.isnan(row[f])}
    r = post(client, "/api/simulate", {"symbol": sym, "fy": fy, "overrides": cur})
    assert abs(r["after"]["GRS"] - r["before"]["GRS"]) <= 0.2


def test_simulate_reports_changes_and_bands(client, samples):
    sym = samples["multi_year"]
    fy = get(client, f"/api/company/{sym}")["latest_fy"]
    r = post(client, "/api/simulate", {"symbol": sym, "fy": fy, "overrides": {"specificity_index": 0.9, "hedge_density": 0}})
    changed = {f["feature"] for f in r["features"] if f["changed"]}
    assert changed == {"specificity_index", "hedge_density"}
    assert r["after"]["band"] == analytics.band_of(r["after"]["GRS"])
    assert 0 < r["after"]["GRS"] <= 100
    assert math.isclose(r["delta_grs"], r["after"]["GRS"] - r["before"]["GRS"], abs_tol=0.11)


@pytest.mark.parametrize("body,status,msg", [
    ({}, 400, "symbol and fy"),
    ({"symbol": "TATASTEEL", "fy": "FY2025-26", "overrides": {"not_a_feature": 1}}, 400, "Unknown feature"),
    ({"symbol": "TATASTEEL", "fy": "FY2025-26", "overrides": {"hedge_density": "abc"}}, 400, "must be a number"),
    ({"symbol": "TATASTEEL", "fy": "FY2025-26", "overrides": [1, 2]}, 400, "overrides must be"),
    ({"symbol": "NOPE", "fy": "FY2025-26", "overrides": {}}, 404, "No record"),
    ({"symbol": "TATASTEEL", "fy": "FY1999-00", "overrides": {}}, 404, "No record"),
])
def test_simulate_validation(client, body, status, msg):
    assert msg in post(client, "/api/simulate", body, status)["error"]


def test_simulate_rejects_non_finite(client):
    r = client.post("/api/simulate", data='{"symbol":"TATASTEEL","fy":"FY2025-26","overrides":{"hedge_density":Infinity}}',
                    content_type="application/json")
    assert r.status_code == 400


def test_remediation_path_is_consistent_with_the_simulator(client, store):
    g = store.grs
    latest = g.sort_values("fy").groupby("symbol").tail(1)
    for sym in latest[latest.GRS >= 80].symbol.head(6):
        w = get(client, f"/api/company/{sym}/whatif")
        rem, fy = w["remediation"], w["fy"]
        prev, overrides = rem["start_grs"], {}
        for s in rem["steps"]:
            assert s["grs_after"] < prev and s["feature"] in analytics.ACTION
            prev = s["grs_after"]
            overrides[s["feature"]] = s["to"]
            sim = post(client, "/api/simulate", {"symbol": sym, "fy": fy, "overrides": overrides})
            assert abs(sim["after"]["GRS"] - s["grs_after"]) <= 0.2, (sym, s)
        assert rem["reached"] == (rem["final_grs"] < rem["target_grs"])
        assert len(rem["steps"]) <= 5


def test_whatif_feature_metadata(client, store, samples):
    w = get(client, f"/api/company/{samples['multi_year']}/whatif")
    assert {f["feature"] for f in w["features"]} == set(store.features)
    for f in w["features"]:
        assert f["min"] <= f["max"]
        assert f["actionable"] == (f["feature"] in analytics.ACTION)
        if f["kind"] == "binary":
            assert (f["min"], f["max"]) == (0.0, 1.0)


# ---------------------------------------------------------------- market
def test_market_latest(client, store):
    m = get(client, "/api/market")
    assert m["fy"] == m["fys"][-1]
    rows = m["rows"]
    assert len(rows) == m["tiles"]["filings"] == int((store.grs.fy == m["fy"]).sum())
    assert m["tiles"]["high_or_critical"] == sum(r["GRS"] >= 80 for r in rows)
    assert m["tiles"]["filings_with_flags"] == sum(r["flags"] > 0 for r in rows)
    for b in m["band_mix"]:
        assert sum(b[k] for k in ("Low", "Moderate", "High", "Critical")) == int((store.grs.fy == b["fy"]).sum())
    for h in m["heatmap"]:
        for c in h["cells"]:
            assert c["high_share"] is None or 0 <= c["high_share"] <= 100
    ups = [r["delta"] for r in m["movers_up"]]
    assert ups == sorted(ups, reverse=True)
    assert {s["sector"] for s in m["sector_profile"]} <= set(m["sectors"])


def test_market_earlier_year_and_errors(client):
    m = get(client, "/api/market?fy=FY2022-23")
    assert m["previous_fy"] is None and all(r["delta"] is None for r in m["rows"]) and m["movers_up"] == []
    assert "No filings" in get(client, "/api/market?fy=FY1999-00", 404)["error"]


# ---------------------------------------------------------------- portfolio
def test_portfolio_weights_and_resolution(client, store, samples):
    body = {"holdings": [{"symbol": samples["multi_year"], "weight": 3}, {"symbol": "m&m", "weight": 1},
                         {"symbol": samples["multi_year"].lower(), "weight": 1}, {"symbol": "NOT_REAL"}]}
    p = post(client, "/api/portfolio", body)
    assert p["unknown"] == ["NOT_REAL"]
    syms = {h["symbol"]: h for h in p["holdings"]}
    assert set(syms) == {samples["multi_year"], "MandM"}
    assert math.isclose(sum(h["weight"] for h in p["holdings"]), 1, abs_tol=1e-3)
    assert math.isclose(syms[samples["multi_year"]]["weight"], 0.8, abs_tol=1e-3)  # duplicates are summed
    assert math.isclose(p["weighted_grs"], sum(h["weight"] * h["GRS"] for h in p["holdings"]), abs_tol=0.1)
    assert math.isclose(sum(v for v in p["band_exposure"].values()), 100, abs_tol=0.2)


@pytest.mark.parametrize("body,msg", [
    ({}, "at least one holding"), ({"holdings": []}, "at least one holding"), ({"holdings": "TCS"}, "at least one holding"),
    ({"holdings": [{"symbol": "TCS", "weight": -1}]}, "zero or positive"),
    ({"holdings": [{"symbol": "TCS", "weight": "lots"}]}, "must be a number"),
    ({"holdings": ["TCS"]}, "must be an object"),
    ({"holdings": [{"symbol": "TCS"}] * 501}, "At most 500"),
])
def test_portfolio_validation(client, body, msg):
    assert msg in post(client, "/api/portfolio", body, 400)["error"]


def test_portfolio_all_unknown_or_zero_weight(client):
    p = post(client, "/api/portfolio", {"holdings": [{"symbol": "NOPE1"}, {"symbol": "NOPE2"}]})
    assert p["holdings"] == [] and p["weighted_grs"] is None and len(p["unknown"]) == 2
    p = post(client, "/api/portfolio", {"holdings": [{"symbol": "TCS", "weight": 0}]})
    assert p["holdings"] == []


# ---------------------------------------------------------------- methodology
def test_methodology(client, store):
    m = get(client, "/api/methodology")
    assert m["coverage"]["filings"] == len(store.grs)
    imp = [f["mean_abs_shap"] for f in m["global_importance"]]
    assert imp == sorted(imp, reverse=True) and len(imp) == len(store.features)
    assert "XGBoost — GRS" in m["models"]
    assert set(m["pillars"]) == set(analytics.PILLARS)
