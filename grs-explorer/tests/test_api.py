"""Backend scenarios for every endpoint the UI calls, including the failure paths."""
import json

import pytest

import app as app_module
import llm_providers


def strict_json(resp):
    """Parse the way a browser does: NaN/Infinity are invalid JSON and make JSON.parse throw."""
    def reject(const):
        raise ValueError(f"non-standard JSON constant {const} in response")
    return json.loads(resp.get_data(as_text=True), parse_constant=reject)


# ---------- page + coverage ----------
def test_index_renders_with_all_providers(client):
    r = client.get("/")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    for key in llm_providers.PRESETS:
        assert f'value="{key}"' in html


def test_coverage(client, store):
    d = strict_json(client.get("/api/coverage"))
    assert d["companies"] == store.grs.symbol.nunique()
    assert d["fy_start"] <= d["fy_end"]


# ---------- search ----------
def test_search_without_query_returns_top_25_by_risk(client):
    rows = strict_json(client.get("/api/companies"))
    assert len(rows) == 25
    scores = [r["latest_grs"] for r in rows]
    assert scores == sorted(scores, reverse=True)


@pytest.mark.parametrize("q", ["(", "[", "a+", "*", "\\", "?", ".*", "%", "'", "&"])
def test_search_treats_regex_characters_literally(client, q):
    r = client.get("/api/companies", query_string={"q": q})
    assert r.status_code == 200, r.get_data(as_text=True)[:200]
    assert isinstance(strict_json(r), list)


def test_search_matches_symbol_and_name_case_insensitively(client):
    by_name = strict_json(client.get("/api/companies?q=TaTa"))
    assert by_name and all("tata" in (r["company"] + r["symbol"]).lower() for r in by_name)


def test_search_ranks_exact_symbol_first(client, samples):
    sym = samples["multi_year"]
    rows = strict_json(client.get("/api/companies", query_string={"q": sym.lower()}))
    assert rows[0]["symbol"] == sym


def test_search_no_match_returns_empty_list(client):
    assert strict_json(client.get("/api/companies?q=zzqqxxnotacompany")) == []


def test_search_results_have_no_missing_names(client, samples):
    # symbols containing '&' have no company name in the raw data; that used to put NaN in the JSON
    rows = strict_json(client.get("/api/companies", query_string={"q": samples["ampersand"].lower()}))
    assert rows and all(isinstance(r["company"], str) and r["company"] for r in rows)


def test_search_reports_each_companys_latest_filing(client, store, samples):
    sym = samples["multi_year"]
    row = next(r for r in strict_json(client.get("/api/companies", query_string={"q": sym})) if r["symbol"] == sym)
    fys = sorted(store.grs[store.grs.symbol == sym].fy, key=app_module.fy_sort_key)
    assert row["latest_fy"] == fys[-1]


# ---------- company ----------
COMPANY_KEYS = {"symbol", "company", "sector", "fys", "latest_fy", "history", "kpis", "claims", "verifications",
                "talk_walk_trend", "all_features", "sector_distribution", "claim_breakdown"}


@pytest.mark.parametrize("kind", ["multi_year", "single_year", "critical", "ampersand", "contradicted", "hyphenated"])
def test_company_payload_is_complete_and_browser_parseable(client, samples, kind):
    sym = samples[kind]
    if sym is None:
        pytest.skip(f"no {kind} company in this dataset")
    d = strict_json(client.get(f"/api/company/{sym}"))
    assert COMPANY_KEYS <= d.keys()
    assert d["company"] and d["company"].lower() != "nan"
    assert len(d["history"]) == len(d["fys"]) == len(d["talk_walk_trend"])
    assert d["history"][-1]["fy"] == d["latest_fy"]
    assert all(h["company"] == h["company"] and h["company"] for h in d["history"])
    dist = d["sector_distribution"]
    assert 1 <= dist["rank"] <= dist["count"] == len(dist["scores"])
    assert round(d["history"][-1]["GRS"], 1) == dist["company_score"]
    assert len(d["all_features"]) == len(app_module.get_store().features)


def test_ampersand_company_gets_a_readable_name(client, samples):
    d = strict_json(client.get(f"/api/company/{samples['ampersand']}"))
    assert "&" in d["company"] or d["company"] != samples["ampersand"]


def test_unknown_company_is_404_json(client):
    r = client.get("/api/company/NOT_A_REAL_SYMBOL")
    assert r.status_code == 404
    assert "No filings" in r.get_json()["error"]


@pytest.mark.slow
def test_every_company_is_browser_parseable(client, store):
    failures = []
    for sym in store.grs.symbol.unique():
        r = client.get(f"/api/company/{sym}")
        try:
            assert r.status_code == 200
            strict_json(r)
        except (AssertionError, ValueError) as e:
            failures.append((sym, str(e)[:120]))
    assert not failures, failures[:10]


# ---------- memo ----------
def memo_body(client, sym, **extra):
    fy = strict_json(client.get(f"/api/company/{sym}"))["latest_fy"]
    return {"symbol": sym, "fy": fy, **extra}


def test_offline_memo(client, samples):
    r = client.post("/api/memo", json=memo_body(client, samples["multi_year"]))
    d = strict_json(r)
    assert r.status_code == 200 and d["mode_used"] == "offline"
    assert d["memo"]["headline"] and d["memo"]["limitations"]
    assert d["guard_issues"] == [] and d["llm_error"] is None


@pytest.mark.parametrize("payload,status,msg", [
    ({}, 400, "symbol and fy"),
    ({"symbol": "TATASTEEL"}, 400, "symbol and fy"),
    ({"symbol": "NOPE", "fy": "FY2024-25"}, 404, "No record"),
    ({"symbol": "TATASTEEL", "fy": "FY1999-00"}, 404, "No record"),
    ({"symbol": "TATASTEEL", "fy": "FY2024-25", "provider": "bogus", "api_key": "k"}, 400, "Unknown provider"),
    ({"symbol": "TATASTEEL", "fy": "FY2024-25", "provider": "openai"}, 400, "API key is required"),
    ({"symbol": "TATASTEEL", "fy": "FY2024-25", "provider": "openai", "api_key": "   "}, 400, "API key is required"),
])
def test_memo_validation(client, payload, status, msg):
    r = client.post("/api/memo", json=payload)
    assert r.status_code == status
    assert msg in r.get_json()["error"]


@pytest.mark.parametrize("raw", ["not json", "[1, 2]", '"a string"'])
def test_memo_rejects_malformed_body(client, raw):
    r = client.post("/api/memo", data=raw, content_type="application/json")
    assert r.status_code == 400
    assert "error" in r.get_json()


def test_memo_falls_back_when_llm_endpoint_unreachable(client, samples):
    body = memo_body(client, samples["multi_year"], provider="custom", api_key="sk-test",
                     model="m", base_url="http://127.0.0.1:9/v1")
    d = strict_json(client.post("/api/memo", json=body))
    assert d["mode_used"] == "offline (llm failed)"
    assert "Could not reach" in d["llm_error"]
    assert "sk-test" not in json.dumps(d)  # the key never comes back to the browser


def _fake_llm(monkeypatch, text):
    monkeypatch.setattr(llm_providers, "call_llm_json", lambda *a, **k: text)


def test_memo_uses_grounded_llm_output(client, samples, monkeypatch):
    sym = samples["multi_year"]
    body = memo_body(client, sym, provider="openai", api_key="sk-test")
    s1 = strict_json(client.get(f"/api/company/{sym}"))["history"][-1]["drivers"][0]
    memo = {"headline": "Elevated triage priority.",
            "key_drivers": [{"driver": s1["feature"], "evidence_ids": ["S1"], "explanation": "Top SHAP driver."}],
            "mitigating_factors": [], "suggested_procedures": ["Recompute intensity."], "limitations": ["Triage only."]}
    _fake_llm(monkeypatch, "```json\n" + json.dumps(memo) + "\n```")
    d = strict_json(client.post("/api/memo", json=body))
    assert d["mode_used"] == "llm" and d["memo"]["headline"] == "Elevated triage priority."


@pytest.mark.parametrize("text,expect_error", [
    ("this is not json", True),
    ("[1, 2, 3]", True),          # valid JSON, wrong shape
    ('{"headline": "x"}', True),  # missing required memo fields
    ("", True),
])
def test_memo_falls_back_on_bad_llm_output(client, samples, monkeypatch, text, expect_error):
    _fake_llm(monkeypatch, text)
    d = strict_json(client.post("/api/memo", json=memo_body(client, samples["multi_year"], provider="openai", api_key="k")))
    assert d["mode_used"] == "offline (llm failed)"
    assert bool(d["llm_error"]) is expect_error


def test_memo_guard_rejects_hallucinated_numbers(client, samples, monkeypatch):
    memo = {"headline": "GRS is 987654.3 and fraud is proven.",
            "key_drivers": [{"driver": "made up", "evidence_ids": ["Z99"], "explanation": "x"}],
            "mitigating_factors": [], "suggested_procedures": [], "limitations": []}
    _fake_llm(monkeypatch, json.dumps(memo))
    d = strict_json(client.post("/api/memo", json=memo_body(client, samples["multi_year"], provider="openai", api_key="k")))
    assert d["mode_used"] == "offline (guard fallback)"
    assert any("987654.3" in i for i in d["guard_issues"]) and any("Z99" in i for i in d["guard_issues"])


def test_llm_provider_wraps_network_errors():
    with pytest.raises(llm_providers.LLMError, match="Could not reach"):
        llm_providers.call_llm_json("custom", "k", "s", "u", model="m", base_url="http://127.0.0.1:9/v1")


# ---------- refresh ----------
def test_refresh_reloads_store(client):
    before = app_module.get_store()
    body = client.post("/api/refresh").get_json()
    assert body["status"] == "reloaded" and body["snapshot"]  # every output is snapshotted for drift tracking
    after = app_module.get_store()
    assert after is not before
    assert after.grs.company.notna().all()  # the name backfill is re-applied after a reload
