"""GRS Explorer — a browsable product on top of the thesis pipeline.

Search a company already covered by the NSE BRSR dataset and get its full
explainable Greenwashing Risk Score analysis: score trend, SHAP drivers,
KPI vs sector benchmarking, flagged claim sentences, and an auditor-style
memo. The memo can be produced deterministically (always available) or by
any LLM you plug in your own key for (Anthropic, OpenAI, Gemini, NVIDIA
NIM, or a custom OpenAI-compatible endpoint).

Nothing here is hardcoded from a point-in-time snapshot: every response is
read live from the parquet/CSV files the thesis pipeline (src/01..09)
produces, so re-running that pipeline each quarter and hitting
POST /api/refresh is all it takes to bring the product current.
"""
import json
import math
import os
import sys
import threading
from pathlib import Path
from urllib.parse import urlparse

import pandas as pd
from flask import Flask, Response, jsonify, redirect, render_template, request
from flask.json.provider import DefaultJSONProvider
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from common import FY_ORDER  # noqa: E402
import importlib
pipeline = importlib.import_module("09_agentic_pipeline")  # module name starts with a digit

import analytics  # noqa: E402
import filing  # noqa: E402
import history  # noqa: E402
import llm_providers  # noqa: E402



class SafeJSONProvider(DefaultJSONProvider):
    """Browsers reject NaN/Infinity in JSON (JSON.parse throws), so a single
    missing value anywhere in a response would make the whole company
    unopenable in the UI. Emit null instead."""

    @staticmethod
    def _clean(o):
        if isinstance(o, float) and not math.isfinite(o):
            return None
        if isinstance(o, dict):
            return {k: SafeJSONProvider._clean(v) for k, v in o.items()}
        if isinstance(o, (list, tuple)):
            return [SafeJSONProvider._clean(v) for v in o]
        return o

    def dumps(self, obj, **kwargs):
        return super().dumps(self._clean(obj), **kwargs)


app = Flask(__name__)
app.json = SafeJSONProvider(app)

_lock = threading.Lock()
_store = None


def display_name(symbol):
    """NSE symbols spell '&' as 'and' (MandM, JandKBANK) — undo that for a readable fallback name."""
    return symbol.replace("and", "&") if symbol.replace("and", "").isupper() else symbol


def load_store():
    store = pipeline.EvidenceStore()
    # ~13 filings (all symbols containing '&') carry no company name in the XBRL; borrow
    # the name from another year of the same symbol, else fall back to the symbol itself.
    known = store.grs.dropna(subset=["company"]).groupby("symbol").company.last()
    missing = store.grs.company.isna()
    store.grs.loc[missing, "company"] = store.grs.loc[missing, "symbol"].map(
        lambda s: known.get(s, display_name(s)))
    # a few XBRL company names carry mojibake (U+FFFD) from the source filing; drop it for display
    store.grs["company"] = (store.grs.company.str.replace("\ufffd", "", regex=False)
                            .str.replace(r"\s+", " ", regex=True).str.strip())
    return analytics.attach(store)


def get_store():
    global _store
    with _lock:
        if _store is None:
            _store = load_store()
            try:
                _store.snapshot_id = history.ensure_snapshot(_store)
            except OSError as e:  # read-only disk etc.: drift tracking is optional, the app is not
                app.logger.warning("Could not write score snapshot: %s", e)
                _store.snapshot_id = None
        return _store


def fy_sort_key(fy):
    return FY_ORDER.index(fy) if fy in FY_ORDER else fy


def talk_walk(store, symbol, fy):
    """The TALK-WALK gap is the actual labeling mechanism behind the GRS (see
    METHODOLOGY.md) but score() never surfaces it — pull it straight from the
    raw scored row so the product can show *why* a filing was flagged, not
    just that it was."""
    row = store.grs[(store.grs.symbol == symbol) & (store.grs.fy == fy)].iloc[0]

    def num(v):
        return None if pd.isna(v) else round(float(v), 3)

    return {"fy": fy, "talk_z": num(row.TALK_z), "walk_z": num(row.WALK_z), "gap": num(row.GAP),
            "decoupled": bool(row.DECOUPLED) if not pd.isna(row.DECOUPLED) else None,
            "broken_promise": bool(row.BROKEN_PROMISE) if not pd.isna(row.BROKEN_PROMISE) else None}


def all_feature_contributions(store, symbol, fy):
    """Every model feature's SHAP contribution and sector percentile, not just
    the top 6 score() caps itself to — the full picture behind the GRS."""
    row = store.grs[(store.grs.symbol == symbol) & (store.grs.fy == fy)].iloc[0]
    shap_row = store.shap[(store.shap.symbol == symbol) & (store.shap.fy == fy)].iloc[0][store.features].astype(float)
    peers = store.grs[(store.grs.fy == fy) & (store.grs.sector == row.sector)]
    out = []
    for f in shap_row.abs().sort_values(ascending=False).index:
        v = row[f]
        pct = None if pd.isna(v) else round(float((peers[f] < v).mean() * 100))
        out.append({"feature": f, "description": store.desc[f], "value": None if pd.isna(v) else round(float(v), 4),
                    "sector_percentile": pct, "shap": round(float(shap_row[f]), 4),
                    "direction": "raises risk" if shap_row[f] > 0 else "lowers risk"})
    return out


def sector_distribution(store, symbol, fy):
    row = store.grs[(store.grs.symbol == symbol) & (store.grs.fy == fy)].iloc[0]
    peers = store.grs[(store.grs.fy == fy) & (store.grs.sector == row.sector)]
    scores = sorted(round(float(x), 1) for x in peers.GRS.tolist())
    rank = int((peers.GRS > row.GRS).sum()) + 1  # 1 = riskiest in sector-year
    return {"sector": row.sector, "fy": fy, "company_score": round(float(row.GRS), 1),
            "scores": scores, "rank": rank, "count": len(peers)}


def claim_breakdown(store, symbol, fy):
    s = store.sent[(store.sent.symbol == symbol) & (store.sent.fy == fy) & (store.sent.claim_yes >= 0.5)]
    if s.empty:
        return {"total": 0, "by_topic": {}, "quantified_share": None, "hedge_rate": None,
                "puffery_rate": None, "aspirational_rate": None}
    return {"total": int(len(s)), "by_topic": s.topic.value_counts().to_dict(),
            "quantified_share": round(float(s.quant.mean()), 3),
            "hedge_rate": round(float((s.hedge > 0).mean()), 3),
            "puffery_rate": round(float((s.puff > 0).mean()), 3),
            "aspirational_rate": round(float((s.aspire > 0).mean()), 3)}


@app.get("/")
def index():
    return render_template("index.html", providers=llm_providers.PRESETS)


@app.get("/api/coverage")
def api_coverage():
    store = get_store()
    fys = sorted(store.grs.fy.unique().tolist(), key=fy_sort_key)
    return jsonify({"companies": int(store.grs.symbol.nunique()), "fy_start": fys[0], "fy_end": fys[-1]})


@app.get("/api/companies")
def api_companies():
    q = (request.args.get("q") or "").strip().lower()
    store = get_store()
    latest = store.grs.sort_values("fy", key=lambda c: c.map(fy_sort_key)).groupby("symbol").tail(1)
    if q:
        sym, name = latest.symbol.str.lower(), latest.company.str.lower()
        # regex=False: a query like "(" or "a+" must be a literal search, not a regex (was a 500)
        mask = sym.str.contains(q, na=False, regex=False) | name.str.contains(q, na=False, regex=False)
        latest = latest[mask].assign(
            _match=lambda d: d.symbol.str.lower().eq(q).map({True: 0, False: 2})
            - d.symbol.str.lower().str.startswith(q).astype(int)
            - d.company.str.lower().str.startswith(q).astype(int))
        latest = latest.sort_values(["_match", "GRS"], ascending=[True, False]).head(25)
    else:
        latest = latest.sort_values("GRS", ascending=False).head(25)
    return jsonify([
        {"symbol": r.symbol, "company": r.company, "sector": r.sector, "latest_fy": r.fy,
         "latest_grs": round(float(r.GRS), 1), "latest_band": r.GRS_band}
        for r in latest.itertuples()
    ])


@app.get("/api/company/<symbol>")
def api_company(symbol):
    store = get_store()
    rows = store.grs[store.grs.symbol == symbol]
    if rows.empty:
        return jsonify({"error": f"No filings found for '{symbol}' in the dataset"}), 404

    fys = sorted(rows.fy.unique().tolist(), key=fy_sort_key)
    history, talk_walk_trend = [], []
    for fy in fys:
        try:
            score = store.score(symbol, fy)
        except KeyError:
            continue
        history.append(score)
        talk_walk_trend.append(talk_walk(store, symbol, fy))

    latest_fy = fys[-1]
    # ?fy= analyses an earlier filing; the trend/history always covers every year
    focus_fy = request.args.get("fy") or latest_fy
    if focus_fy not in fys:
        return jsonify({"error": f"{symbol} has no filing for {focus_fy}. Available: {', '.join(fys)}"}), 404
    kpis = store.kpis(symbol, focus_fy)
    claims = store.claim_sentences(symbol, focus_fy)
    verifications = store.verify(symbol, focus_fy)

    focus_row = rows[rows.fy == focus_fy].iloc[0]
    return jsonify({
        "symbol": symbol, "company": focus_row.company, "sector": focus_row.sector,
        "fys": fys, "latest_fy": latest_fy, "focus_fy": focus_fy, "history": history,
        "kpis": kpis, "claims": claims, "verifications": verifications,
        "talk_walk_trend": talk_walk_trend,
        "all_features": all_feature_contributions(store, symbol, focus_fy),
        "sector_distribution": sector_distribution(store, symbol, focus_fy),
        "claim_breakdown": claim_breakdown(store, symbol, focus_fy),
        "red_flags": analytics.red_flags(store, symbol, focus_fy, verifications),
        "waterfall": analytics.waterfall(store, symbol, focus_fy),
        "pillar_history": analytics.pillar_history(store, symbol),
        "yoy": analytics.yoy_changes(store, symbol),
        "pillars": list(analytics.PILLARS),
    })


def _focus(store, symbol):
    """(fy, error_response) for the per-filing endpoints: ?fy= or the company's latest filing."""
    rows = store.grs[store.grs.symbol == symbol]
    if rows.empty:
        return None, (jsonify({"error": f"No filings found for '{symbol}' in the dataset"}), 404)
    fys = sorted(rows.fy.unique().tolist(), key=fy_sort_key)
    fy = request.args.get("fy") or fys[-1]
    if fy not in fys:
        return None, (jsonify({"error": f"{symbol} has no filing for {fy}"}), 404)
    return fy, None


@app.get("/api/company/<symbol>/performance")
def api_performance(symbol):
    store = get_store()
    _, err = _focus(store, symbol)
    if err:
        return err
    try:
        return jsonify(analytics.performance(store, symbol))
    except KeyError as e:
        return jsonify({"error": str(e).strip("'")}), 404


@app.get("/api/company/<symbol>/peers")
def api_peers(symbol):
    store = get_store()
    fy, err = _focus(store, symbol)
    if err:
        return err
    k = min(max(request.args.get("k", default=5, type=int) or 5, 1), 15)
    try:
        return jsonify(analytics.peers(store, symbol, fy, k=k, basis=request.args.get("basis") or "balanced"))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


@app.get("/api/company/<symbol>/claims")
def api_claims(symbol):
    store = get_store()
    fy, err = _focus(store, symbol)
    if err:
        return err
    return jsonify(analytics.claims_explorer(store, symbol, fy))


@app.get("/api/company/<symbol>/filing")
def api_filing(symbol):
    store = get_store()
    fy, err = _focus(store, symbol)
    if err:
        return err
    try:
        return jsonify(filing.annotate(store, symbol, fy))
    except filing.FilingUnavailable as e:
        return jsonify({"error": str(e)}), 404


@app.get("/api/company/<symbol>/filing/source")
def api_filing_source(symbol):
    """Send the browser straight to NSE, for when the server itself cannot load the PDF."""
    store = get_store()
    fy, err = _focus(store, symbol)
    if err:
        return err
    try:
        url = filing.pdf_url(symbol, fy)
    except filing.FilingUnavailable as e:
        return jsonify({"error": str(e)}), 404
    parts = urlparse(url)
    if parts.scheme != "https" or parts.hostname not in filing.ALLOWED_HOSTS:
        return jsonify({"error": "The filing's PDF link does not point to NSE."}), 404
    return redirect(url)


@app.get("/api/company/<symbol>/filing/page/<int:number>")
def api_filing_page(symbol, number):
    store = get_store()
    fy, err = _focus(store, symbol)  # also guarantees symbol and fy are known values before touching disk
    if err:
        return err
    try:
        png = filing.page_png(symbol, fy, number)
    except filing.FilingUnavailable as e:
        return jsonify({"error": str(e)}), 404
    except IndexError:
        return jsonify({"error": "No such page"}), 404
    return Response(png, mimetype="image/png", headers={"Cache-Control": "private, max-age=3600"})


@app.get("/api/company/<symbol>/whatif")
def api_whatif(symbol):
    store = get_store()
    fy, err = _focus(store, symbol)
    if err:
        return err
    return jsonify({"fy": fy, "features": analytics.whatif_features(store, symbol, fy),
                    "remediation": analytics.remediation_path(store, symbol, fy),
                    "triage_grs": analytics.TRIAGE_GRS})


@app.post("/api/simulate")
def api_simulate():
    body = request.get_json(force=True, silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "Request body must be a JSON object"}), 400
    symbol, fy, overrides = body.get("symbol"), body.get("fy"), body.get("overrides") or {}
    if not symbol or not fy:
        return jsonify({"error": "symbol and fy are required"}), 400
    if not isinstance(overrides, dict):
        return jsonify({"error": "overrides must be an object of feature → value"}), 400
    try:
        return jsonify(analytics.simulate(get_store(), symbol, fy, overrides))
    except KeyError as e:
        return jsonify({"error": str(e).strip("'\"")}), 404
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


@app.get("/api/market")
def api_market():
    try:
        return jsonify(analytics.market(get_store(), request.args.get("fy") or None))
    except KeyError as e:
        return jsonify({"error": str(e).strip("'\"")}), 404


@app.post("/api/portfolio")
def api_portfolio():
    body = request.get_json(force=True, silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "Request body must be a JSON object"}), 400
    try:
        return jsonify(analytics.portfolio(get_store(), body.get("holdings")))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


@app.get("/api/methodology")
def api_methodology():
    return jsonify(analytics.methodology(get_store()))


@app.post("/api/memo")
def api_memo():
    body = request.get_json(force=True, silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "Request body must be a JSON object"}), 400
    symbol, fy = body.get("symbol"), body.get("fy")
    provider = body.get("provider") or "offline"
    api_key = (body.get("api_key") or "").strip() or None
    model = body.get("model") or None
    base_url = body.get("base_url") or None

    if not symbol or not fy:
        return jsonify({"error": "symbol and fy are required"}), 400
    if provider != "offline" and provider not in llm_providers.PRESETS:
        return jsonify({"error": f"Unknown provider '{provider}'"}), 400
    if provider != "offline" and not api_key:
        # previously this silently fell back to the offline memo, so the user
        # thought the AI had answered; make the missing key explicit instead
        return jsonify({"error": "An API key is required to generate the memo with an AI provider"}), 400

    store = get_store()
    try:
        score = store.score(symbol, fy)
    except KeyError:
        return jsonify({"error": f"No record for {symbol} {fy}"}), 404

    claims = store.claim_sentences(symbol, fy)
    pack = {"score": score, "kpis": store.kpis(symbol, fy), "claims": claims,
            "verifications": store.verify(symbol, fy)}
    pack["claim_tags"] = pipeline.ExtractorAgent("offline").run(claims)

    llm_error = None
    if provider == "offline":
        memo, mode_used = pipeline.template_memo(pack), "offline"
    else:
        try:
            memo, mode_used = generate_llm_memo(pack, provider, api_key, model, base_url), "llm"
        # ValueError covers malformed JSON; TypeError covers valid JSON of the wrong shape (e.g. a list)
        except (llm_providers.LLMError, ValueError, TypeError, ValidationError) as e:
            llm_error = str(e)
            memo, mode_used = pipeline.template_memo(pack), "offline (llm failed)"

    # The grounding guard checks LLM output for hallucinated numbers/IDs; the
    # deterministic template is itself derived straight from the evidence pack
    # (only its headline rounds GRS to an integer, which the guard's tight
    # tolerance can flag as a false positive), so only gate LLM-produced memos.
    issues = []
    if mode_used == "llm":
        issues = pipeline.grounding_guard(memo, pack)
        if issues:
            memo, mode_used = pipeline.template_memo(pack), "offline (guard fallback)"

    return jsonify({
        "score": score, "kpis": pack["kpis"], "claims": pack["claims"],
        "verifications": pack["verifications"], "memo": memo, "mode_used": mode_used,
        "guard_issues": issues, "llm_error": llm_error,
        "score_model": "models/grs_xgb.json (unconstrained XGBoost)",
    })


def generate_llm_memo(pack, provider, api_key, model, base_url):
    system = pipeline.ExplainerAgent.SYSTEM + (
        "\n\nRespond with ONLY a single JSON object (no markdown fences, no commentary) matching this shape: "
        '{"headline": str, "key_drivers": [{"driver": str, "evidence_ids": [str], "explanation": str}], '
        '"mitigating_factors": [{"driver": str, "evidence_ids": [str], "explanation": str}], '
        '"suggested_procedures": [str], "limitations": [str]}')
    user = ("Evidence pack (the only source of numbers/IDs you may cite):\n" + json.dumps(pack, default=str) +
            f"\n\nInvestigate {pack['score']['company']} ({pack['score']['symbol']}), {pack['score']['fy']} "
            "and write the memo as pure JSON.")
    raw = llm_providers.call_llm_json(provider, api_key, system, user, model=model, base_url=base_url)
    if not isinstance(raw, str) or not raw.strip():
        raise llm_providers.LLMError(f"{provider} returned an empty response")
    data = json.loads(llm_providers.strip_code_fences(raw))
    return pipeline.AuditorMemo(**data).model_dump()


@app.post("/api/refresh")
def api_refresh():
    global _store
    with _lock:
        _store = None
    store = get_store()
    return jsonify({"status": "reloaded", "snapshot": store.snapshot_id})


@app.get("/api/drift")
def api_drift():
    get_store()  # make sure the current output has a snapshot
    try:
        return jsonify(history.drift(request.args.get("from") or None, request.args.get("to") or None))
    except KeyError as e:
        return jsonify({"error": str(e).strip("'\"")}), 404
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


@app.get("/api/company/<symbol>/history")
def api_company_history(symbol):
    get_store()
    return jsonify({"symbol": symbol, "snapshots": history.company_drift(symbol)})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5050))
    app.run(host="127.0.0.1", port=port, debug=True)
