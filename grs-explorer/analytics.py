"""Product analytics on top of the thesis outputs.

Everything here is derived from files the pipeline already writes (no new
modelling): the saved GRS model, its exact SHAP contributions, the KPI panel,
the analysis dataset, the claim sentences and the model metrics. The pillar
groupings, monotone directions and remediation targets mirror
src/08_model_xai.py so the product and the thesis tell the same story.

A note on scores. The published GRS is the within-year percentile of an
*out-of-fold* probability, while models/grs_xgb.json is the final model refit on
all filings (its contributions reproduce shap_values.parquet exactly). What-if
results therefore move the stored out-of-fold log-odds by the change the final
model predicts, then re-rank against the same year's filings: unchanged inputs
give back exactly the published GRS.
"""
import json
import math
import re

import numpy as np
import pandas as pd
import xgboost as xgb

from common import FY_ORDER, INTERIM, PROCESSED, RE_ASPIRE, RE_HEDGE, RE_PUFF, ROOT

# ---------------------------------------------------------------- definitions shared with 08_model_xai.py
PILLARS = {
    "Linguistic quality": ["vagueness_ratio", "specificity_index", "cb_specificity", "hedge_density", "puffery_density",
                           "aspiration_density", "commit_unquantified", "baseline_share"],
    "Consistency": ["cross_year_sim", "verbatim_carryover", "boilerplate_share"],
    "Data integrity": ["intensity_mismatch", "restatement_max", "benford_mad", "kpi_completeness", "scope3_disclosed",
                       "turnover_scale_error", "claim_contradiction_rate"],
    "Assurance": ["core_assured", "ghg_indep_assessed"],
    "Controls": ["log_turnover", "high_impact"],
}
PILLAR_OF = {f: p for p, fs in PILLARS.items() for f in fs}

# +1: higher value is the theorised risk direction; -1: higher value is better
MONO = {"vagueness_ratio": 1, "specificity_index": -1, "cb_specificity": -1, "hedge_density": 1, "puffery_density": 1,
        "aspiration_density": 1, "commit_unquantified": 1, "baseline_share": -1, "boilerplate_share": 1,
        "intensity_mismatch": 1, "restatement_max": 1, "claim_contradiction_rate": 1, "core_assured": -1,
        "ghg_indep_assessed": -1, "kpi_completeness": -1, "turnover_scale_error": 1}

# Disclosure-practice changes a company controls, and the dataset quantile it moves to (None = switch on).
ACTION = {"vagueness_ratio": 0.25, "specificity_index": 0.75, "baseline_share": 0.75, "commit_unquantified": 0.25,
          "boilerplate_share": 0.25, "core_assured": None, "ghg_indep_assessed": None, "scope3_disclosed": None,
          "kpi_completeness": 0.75, "puffery_density": 0.25, "hedge_density": 0.25}
ACTION_TEXT = {
    "vagueness_ratio": "Rewrite vague claims (hedged, aspirational or puffed, with no number) as measurable statements",
    "specificity_index": "Quantify claims with a number and unit, or anchor them to a year or baseline",
    "baseline_share": "State the baseline year/value each environmental claim is measured against",
    "commit_unquantified": "Give every commitment a numeric target and a target year",
    "boilerplate_share": "Replace industry boilerplate with company-specific disclosure",
    "core_assured": "Obtain independent reasonable assurance on BRSR Core",
    "ghg_indep_assessed": "Have GHG emissions independently assessed or assured",
    "scope3_disclosed": "Disclose Scope 3 emissions",
    "kpi_completeness": "Report all six core environmental KPIs (emissions, energy, water, waste)",
    "puffery_density": "Remove unqualified superlatives ('leading', 'world-class', 'significant')",
    "hedge_density": "Cut hedging language ('approximately', 'largely', 'endeavour to')",
}
TRIAGE_GRS = 80  # GRS ≥ 80 = High/Critical, the thesis' triage threshold
BANDS = [(95, "Critical"), (80, "High"), (50, "Moderate"), (0, "Low")]
KPI_UNITS = {"scope1": "tCO2e", "scope2": "tCO2e", "scope3": "tCO2e", "s12": "tCO2e", "energy": "GJ",
             "water_cons": "kL", "water_wd": "kL", "waste_gen": "t", "waste_rec": "t", "turnover_cr": "₹ crore"}


def band_of(grs):
    return next(name for cut, name in BANDS if grs >= cut)


def num(v, nd=4):
    """JSON-safe rounded float (None for missing)."""
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if not math.isfinite(f) else round(f, nd)


def _sigmoid(x):
    return 1.0 / (1.0 + np.exp(-x))


def _logit(p):
    p = min(max(float(p), 1e-6), 1 - 1e-6)
    return math.log(p / (1 - p))


def _norm_sentence(s):
    # identical to src/05_consistency_verification.py so carry-over / boilerplate match the model features
    return s.str.lower().str.replace(r"[^a-z ]", "", regex=True).str.replace(r"\s+", " ", regex=True).str.strip()


# ---------------------------------------------------------------- store extension
def attach(store):
    """Load the extra artefacts the product features need onto an EvidenceStore."""
    store.booster = xgb.Booster()
    store.booster.load_model(str(ROOT / "models" / "grs_xgb.json"))
    store.analysis = pd.read_parquet(PROCESSED / "analysis_dataset.parquet")
    store.metrics = json.load(open(ROOT / "outputs" / "model_metrics.json"))
    store.sent["norm"] = _norm_sentence(store.sent.sentence)
    firms = store.sent.groupby(["fy", "norm"]).symbol.nunique().rename("n_firms")
    store.sent = store.sent.merge(firms.reset_index(), on=["fy", "norm"], how="left")
    store.action_targets = {f: float(store.grs[f].quantile(q)) for f, q in ACTION.items() if q is not None}
    store.feature_range = {f: (float(store.grs[f].quantile(0.01)), float(store.grs[f].quantile(0.99)),
                               float(store.grs[f].min()), float(store.grs[f].max())) for f in store.features}
    # bias term of the final model = SHAP base value
    contribs = _contribs(store, store.grs[store.features].iloc[:1])
    store.base_value = float(contribs[0, -1])
    # pillar SHAP sums for every filing (used by peers, market and sector profiles)
    pil = pd.DataFrame({p: store.shap[fs].astype(float).sum(axis=1) for p, fs in PILLARS.items()})
    store.pillar_shap = pd.concat([store.shap[["symbol", "fy"]].reset_index(drop=True), pil.reset_index(drop=True)], axis=1)
    return store


def _contribs(store, X):
    dm = xgb.DMatrix(X[store.features].astype(float), feature_names=store.features)
    return store.booster.predict(dm, pred_contribs=True)


def _row(df, sym, fy):
    r = df[(df.symbol == sym) & (df.fy == fy)]
    if r.empty:
        raise KeyError(f"No record for {sym} {fy}")
    return r.iloc[0]


def _grs_from_prob(store, sym, fy, p):
    """Within-year percentile of p against every *other* filing that year — the GRS definition."""
    others = store.grs[(store.grs.fy == fy) & (store.grs.symbol != sym)].GRS_prob.values
    return round(100.0 * (float((others < p).sum()) + 1) / (len(others) + 1), 1)


def _pillar_sums(contrib_row, features):
    s = dict(zip(features, contrib_row))
    return {p: round(float(sum(s[f] for f in fs)), 4) for p, fs in PILLARS.items()}


# ---------------------------------------------------------------- explanations
def waterfall(store, sym, fy, top=10):
    """SHAP waterfall in model log-odds: base value → each feature → this filing."""
    s = _row(store.shap, sym, fy)[store.features].astype(float)
    g = _row(store.grs, sym, fy)
    order = s.abs().sort_values(ascending=False).index
    steps = [{"feature": f, "description": store.desc[f], "pillar": PILLAR_OF[f], "shap": num(s[f]),
              "value": num(g[f])} for f in order[:top]]
    rest = order[top:]
    if len(rest):
        steps.append({"feature": f"{len(rest)} other features", "description": "Combined contribution of the remaining inputs",
                      "pillar": None, "shap": num(s[rest].sum()), "value": None})
    final = store.base_value + float(s.sum())
    return {"base": num(store.base_value), "final": num(final), "model_probability": num(_sigmoid(final)), "steps": steps}


def pillar_history(store, sym):
    rows = store.pillar_shap[store.pillar_shap.symbol == sym]
    rows = rows.assign(_o=rows.fy.map(FY_ORDER.index)).sort_values("_o")
    return [{"fy": r.fy, **{p: num(r[p]) for p in PILLARS}} for _, r in rows.iterrows()]


def yoy_changes(store, sym):
    """Why the GRS moved between consecutive filings: change in each feature's SHAP contribution."""
    g = store.grs[store.grs.symbol == sym]
    fys = sorted(g.fy, key=FY_ORDER.index)
    out = []
    for a, b in zip(fys, fys[1:]):
        sa = _row(store.shap, sym, a)[store.features].astype(float)
        sb = _row(store.shap, sym, b)[store.features].astype(float)
        ga, gb = _row(store.grs, sym, a), _row(store.grs, sym, b)
        d = (sb - sa)
        movers = []
        for f in d.abs().sort_values(ascending=False).index[:8]:
            movers.append({"feature": f, "description": store.desc[f], "pillar": PILLAR_OF[f], "delta_shap": num(d[f]),
                           "value_from": num(ga[f]), "value_to": num(gb[f])})
        out.append({"from": a, "to": b, "grs_from": num(ga.GRS, 1), "grs_to": num(gb.GRS, 1),
                    "delta_grs": num(gb.GRS - ga.GRS, 1), "band_from": str(ga.GRS_band), "band_to": str(gb.GRS_band),
                    "pillars": {p: num(d[fs].sum()) for p, fs in PILLARS.items()}, "movers": movers})
    return out


# ---------------------------------------------------------------- red flags
def _sector_pct(df, sym, fy, col):
    r = _row(df, sym, fy)
    peers = df[(df.fy == fy) & (df.sector == r.sector)][col]
    v = r[col]
    return None if pd.isna(v) else float((peers < v).mean() * 100)


def _scale_outliers(store):
    """log10(Scope 1+2 intensity ÷ sector-year median) per filing. |value| ≥ 3 means the emissions figure is
    1,000× off its peers — almost always a unit error (e.g. million tCO2e filed as tCO2e), which the
    pipeline's intensity_mismatch check misses when the reported intensity is wrong too."""
    if getattr(store, "_scale_ratio", None) is None:
        k = store.kpi[store.kpi.int_s12 > 0]
        med = k.groupby(["fy", "sector"]).int_s12.transform("median")
        store._scale_ratio = pd.Series(np.log10(k.int_s12 / med).values, index=pd.MultiIndex.from_frame(k[["symbol", "fy"]]))
    return store._scale_ratio


def red_flags(store, sym, fy, verifications=None):
    """Rule-based audit checklist. Each flag carries the evidence that triggered it."""
    a = _row(store.analysis, sym, fy)
    g = _row(store.grs, sym, fy)
    verifications = store.verify(sym, fy) if verifications is None else verifications
    flags, passed = [], []

    def check(cond, severity, title, detail, ok_title):
        if cond is None:
            return
        (flags.append({"severity": severity, "title": title, "detail": detail}) if cond else passed.append(ok_title))

    n_contra = sum(v["status"] == "contradicted" for v in verifications)
    check(n_contra > 0 if verifications else None, "high", "Claims contradicted by the company's own data",
          f"{n_contra} of {len(verifications)} checkable % reduction claims are not supported by the filed XBRL figures.",
          "Checkable reduction claims are consistent with filed data")
    check(None if pd.isna(a.intensity_mismatch_flag) else bool(a.intensity_mismatch_flag), "high",
          "Reported emission intensity off by a power of ten",
          f"Reported intensity differs from emissions ÷ turnover by ~10^{num(a.intensity_mismatch, 1)} — a unit or scaling error.",
          "Reported intensity matches recomputed intensity")
    ratio = _scale_outliers(store).get((sym, fy))
    check(None if ratio is None or pd.isna(ratio) else abs(ratio) >= 3, "medium", "Emission figures look mis-scaled",
          (f"Scope 1+2 intensity is ~{10 ** round(abs(ratio)):,}× {'below' if (ratio or 0) < 0 else 'above'} the sector median — "
           "most likely a unit error (e.g. million tCO2e filed as tCO2e). Treat emissions-based comparisons with caution.")
          if ratio is not None and not pd.isna(ratio) else "",
          "Emission magnitudes plausible for the sector")
    corrected = [(lab, a.get(col)) for col, lab in (("emissions_rescale", "emissions"), ("energy_rescale", "energy"))
                 if col in a.index and not pd.isna(a.get(col)) and a.get(col) != 1]
    if corrected:
        flags.append({"severity": "low", "title": "Filed in the wrong unit (corrected by the pipeline)",
                      "detail": "; ".join(f"{lab} were filed {('×' + format(1 / f, ',.0f') + ' too large') if f < 1 else ('×' + format(f, ',.0f') + ' too small')} "
                                          f"and were rescaled after cross-checking against energy use and turnover" for lab, f in corrected) + "."})
    check(bool(a.env_noncompliance), "high", "Environmental non-compliance disclosed",
          "The filing reports non-compliance with environmental law or regulation.",
          "No environmental non-compliance disclosed")
    check(None if pd.isna(g.DECOUPLED) else bool(g.DECOUPLED), "high", "Talk–walk decoupling",
          f"Sector-relative claims outpace sector-relative performance (gap {num(g.GAP, 2)}, top 20% of the year).",
          "Claims are in line with measured performance")
    check(bool(a.turnover_scale_error), "medium", "Turnover tagged in the wrong unit",
          "Turnover is XBRL-tagged in ₹ lakh/crore while declared as ₹ — every per-revenue intensity is distorted.",
          "Turnover unit consistent with revenue fields")
    restated = [(k, a[f"restate_{k}"]) for k in ("s12", "energy", "water") if not pd.isna(a[f"restate_{k}"])]
    big = [(k, v) for k, v in restated if abs(v) >= math.log(1.10)]
    if restated:
        names = {"s12": "Scope 1+2 emissions", "energy": "energy use", "water": "water consumption"}
        check(bool(big), "medium", "Prior-year figures restated",
              "; ".join(f"{names[k]} changed {num((math.exp(v) - 1) * 100, 1)}% vs. originally filed" for k, v in big) + ".",
              "Prior-year figures match what was originally filed")
    carry = _sector_pct(store.grs, sym, fy, "verbatim_carryover")
    check(None if carry is None else carry >= 90, "medium", "Narrative copied from last year",
          f"{num(g.verbatim_carryover * 100, 0)}% of sentences repeat the previous filing verbatim (top decile of sector).",
          "Narrative is updated year to year")
    n_claims = a.n_claims if not pd.isna(a.n_claims) else 0
    check(None if pd.isna(g.specificity_index) or n_claims < 5 else g.specificity_index == 0, "medium",
          "No quantified environmental claims",
          f"None of {int(n_claims)} environmental claims carries a number with a unit or a dated baseline.",
          "Some environmental claims are quantified")
    unassured = not bool(g.core_assured) and not bool(g.ghg_indep_assessed)
    check(unassured, "medium" if bool(g.high_impact) else "low", "No independent assurance",
          "Neither BRSR Core nor GHG data is independently assured" + (" — in a high-impact sector." if bool(g.high_impact) else "."),
          "Independent assurance obtained")
    check(None if pd.isna(g.kpi_completeness) else g.kpi_completeness < 1, "low", "Core KPIs missing",
          f"Only {round(float(g.kpi_completeness) * 6)} of 6 core environmental KPIs are reported.",
          "All six core KPIs reported")
    check(not bool(g.scope3_disclosed), "low", "Scope 3 not disclosed", "Value-chain emissions are not reported.",
          "Scope 3 disclosed")
    boiler = _sector_pct(store.grs, sym, fy, "boilerplate_share")
    check(None if boiler is None else boiler >= 90, "low", "Heavy industry boilerplate",
          f"{num(g.boilerplate_share * 100, 0)}% of sentences appear verbatim in ≥6 other companies' filings.",
          "Disclosure is company-specific")
    # With ~60 figures per filing almost every MAD exceeds Nigrini's 0.015 cut-off, so flag relative to the
    # year instead: the 5% most anomalous first-digit distributions among filings with ≥50 figures.
    benford_ok = not pd.isna(a.benford_mad) and not pd.isna(a.benford_n) and a.benford_n >= 50
    if benford_ok:
        yr = store.analysis[(store.analysis.fy == fy) & (store.analysis.benford_n >= 50)].benford_mad
        cut = float(yr.quantile(0.95))
    check(a.benford_mad >= cut if benford_ok else None, "info", "Unusual first-digit pattern (Benford)",
          f"First-digit MAD {num(a.benford_mad, 4)} over {int(a.benford_n)} figures — among the 5% most anomalous "
          "filings this year. A statistical signal worth a look, not evidence of manipulation.",
          "First-digit pattern typical for the year (Benford)")
    for col, label in (("hedge_density", "Hedging"), ("puffery_density", "Puffery")):
        pct = _sector_pct(store.grs, sym, fy, col)
        check(None if pct is None else pct >= 90, "low", f"{label} in the sector's top decile",
              f"{label} words per 100 claim words: {num(g[col], 2)} ({round(pct)}th percentile in sector).",
              f"{label} not unusually high for the sector")
    order = {"high": 0, "medium": 1, "low": 2, "info": 3}
    flags.sort(key=lambda f: order[f["severity"]])
    return {"flags": flags, "passed": passed,
            "counts": {s: sum(f["severity"] == s for f in flags) for s in order}}


# ---------------------------------------------------------------- environmental performance (the "walk")
def performance(store, sym):
    k = store.kpi[store.kpi.symbol == sym]
    if k.empty:
        raise KeyError(f"No KPI panel for {sym}")
    k = k.assign(_o=k.fy.map(FY_ORDER.index)).sort_values("_o")
    series_spec = [("s12", "Scope 1+2 emissions", "s12"), ("scope1", "Scope 1 emissions", "scope1_CY"),
                   ("scope2", "Scope 2 emissions", "scope2_CY"), ("scope3", "Scope 3 emissions", "scope3_CY"),
                   ("energy", "Energy consumption", "energy_CY"), ("water_cons", "Water consumption", "water_cons_CY"),
                   ("water_wd", "Water withdrawal", "water_wd_CY"), ("waste_gen", "Waste generated", "waste_gen_CY"),
                   ("waste_rec", "Waste recovered", "waste_rec_CY"), ("turnover_cr", "Turnover", "turnover_cr")]
    absolute = []
    for key, label, col in series_spec:
        vals = [num(v, 2) for v in k[col]]
        if any(v is not None for v in vals):
            absolute.append({"key": key, "label": label, "unit": KPI_UNITS[key], "values": vals})

    ratio_spec = [("int_s12", "Scope 1+2 intensity", "tCO2e / ₹ crore", 1), ("int_energy", "Energy intensity", "GJ / ₹ crore", 1),
                  ("int_water", "Water intensity", "kL / ₹ crore", 1), ("renew_share", "Renewable energy share", "share", -1),
                  ("waste_recovery", "Waste recovery rate", "share", -1)]
    relative = []
    for col, label, unit, worse in ratio_spec:
        vals, med = [], []
        for _, r in k.iterrows():
            vals.append(num(r[col], 4))
            peers = store.kpi[(store.kpi.fy == r.fy) & (store.kpi.sector == r.sector)][col]
            med.append(num(peers.median(), 4))
        if any(v is not None for v in vals):
            relative.append({"key": col, "label": label, "unit": unit, "higher_is_worse": worse > 0,
                             "values": vals, "sector_median": med})

    restatements = []
    for _, r in k.iterrows():
        for key, label, orig, now in (("s12", "Scope 1+2 emissions", "s12_orig_prev", "s12_PY"),
                                      ("energy", "Energy", "energy_orig_prev", "energy_PY"),
                                      ("water", "Water consumption", "water_orig_prev", "water_cons_PY")):
            o, n = r.get(orig), r.get(now)
            if pd.isna(o) or pd.isna(n) or o == 0:
                continue
            restatements.append({"fy": r.fy, "metric": label, "unit": KPI_UNITS["water_cons" if key == "water" else key],
                                 "originally_filed": num(o, 2), "restated": num(n, 2), "change_pct": num((n / o - 1) * 100, 1)})

    integrity = []
    for _, r in k.iterrows():
        integrity.append({"fy": r.fy, "benford_mad": num(r.benford_mad, 4), "benford_n": num(r.benford_n, 0),
                          "intensity_reported": num(r.int_s12_rep_CY, 6), "intensity_recomputed": num(r.int_s12, 6),
                          "intensity_mismatch": num(r.intensity_mismatch, 2),
                          "turnover_status": None if pd.isna(r.turnover_status) else str(r.turnover_status),
                          "core_assured": None if pd.isna(r.core_assured) else bool(r.core_assured),
                          "ghg_assessed": None if pd.isna(r.ghg_indep_assessed) else bool(r.ghg_indep_assessed)})
    return {"fys": k.fy.tolist(), "absolute": absolute, "relative": relative, "restatements": restatements,
            "integrity": integrity}


# ---------------------------------------------------------------- peers
PEER_BASES = ("balanced", "size", "industry", "footprint", "disclosure")
_FOOTPRINT = ("int_s12", "int_energy", "int_water")
_DISCLOSURE = PILLARS["Linguistic quality"] + PILLARS["Consistency"]


def _nic(v):
    m = re.search(r"\d{2,5}", str(v)) if v is not None and not pd.isna(v) else None
    return m.group(0) if m else ""


def _nic_level(a, b):
    """Shared NIC digits: 4 = same class, 3 = group, 2 = division, 0 = different/unknown."""
    for n in (4, 3, 2):
        if len(a) >= n and len(b) >= n and a[:n] == b[:n]:
            return n
    return 0


def _zdist(cohort, me, cols, log=False):
    """Mean |z| distance to `me` over the columns both have, in cohort-sd units (NaN if none shared)."""
    X = cohort[list(cols)].astype(float)
    if log:
        X = np.log10(X.where(X > 0))
    sd = X.std().replace(0, np.nan)
    Z = (X - X.loc[me]) / sd
    return Z.abs().mean(axis=1, skipna=True)


def peers(store, sym, fy, k=5, basis="balanced"):
    if basis not in PEER_BASES:
        raise ValueError(f"basis must be one of {', '.join(PEER_BASES)}")
    g = store.grs
    me_row = _row(g, sym, fy)
    a = store.analysis[store.analysis.fy == fy].drop_duplicates("symbol").set_index("symbol")
    cohort = g[(g.fy == fy) & (g.sector == me_row.sector)].drop_duplicates("symbol").set_index("symbol")
    cohort = cohort.join(a[list(_FOOTPRINT) + ["nic_code", "turnover_cr"]], how="left")

    size_d = (cohort.log_turnover - cohort.loc[sym, "log_turnover"]).abs() / (cohort.log_turnover.std() or 1)
    my_nic = _nic(cohort.loc[sym, "nic_code"])
    nic_lvl = cohort.nic_code.map(lambda v: _nic_level(my_nic, _nic(v)))
    foot_d = _zdist(cohort, sym, _FOOTPRINT, log=True)
    disc_d = _zdist(cohort, sym, _DISCLOSURE)
    ind_d = (4 - nic_lvl) / 2  # 0 (same class) … 2 (different division)

    note = None
    if basis == "size":
        d = size_d
    elif basis == "industry":
        d = ind_d * 3 + size_d * 0.5
        if not my_nic:
            note = "No NIC code on this filing — matched on size instead."
    elif basis == "footprint":
        d = foot_d + size_d * 0.2
        if foot_d.drop(sym).isna().all() or pd.isna(cohort.loc[sym, list(_FOOTPRINT)]).all():
            d, note = size_d, "No emission/energy/water intensities on this filing — matched on size instead."
    elif basis == "disclosure":
        d = disc_d
    else:
        d = size_d * 0.4 + ind_d * 0.3 + foot_d.fillna(foot_d.median()).fillna(1) * 0.3
    near = d.drop(sym).dropna().sort_values().head(k).index

    pil = store.pillar_shap[store.pillar_shap.fy == fy].drop_duplicates("symbol").set_index("symbol")
    pct = pil.loc[pil.index.intersection(cohort.index), list(PILLARS)].rank(pct=True).mul(100).round(0)
    me_turn = cohort.loc[sym, "turnover_cr"]

    def why(s):
        bits = []
        lvl = int(nic_lvl.get(s, 0))
        if lvl:
            bits.append({4: "same NIC class", 3: "same NIC group", 2: "same NIC division"}[lvl] + f" ({_nic(cohort.loc[s, 'nic_code'])})")
        t = cohort.loc[s, "turnover_cr"]
        if t and me_turn and not pd.isna(t) and not pd.isna(me_turn):
            r = t / me_turn
            bits.append(f"{r:.1f}× the turnover" if r >= 1 else f"{1 / r:.1f}× smaller")
        if not pd.isna(foot_d.get(s)) and s != sym:
            bits.append(f"footprint distance {foot_d[s]:.2f} sd")
        if basis == "disclosure" and not pd.isna(disc_d.get(s)):
            bits.append(f"disclosure distance {disc_d[s]:.2f} sd")
        return " · ".join(bits)

    def entry(s):
        r = cohort.loc[s]
        return {"symbol": s, "company": r.company, "GRS": num(r.GRS, 1), "band": str(r.GRS_band),
                "turnover_cr": num(r.turnover_cr, 0), "decoupled": None if pd.isna(r.DECOUPLED) else bool(r.DECOUPLED),
                "gap": num(r.GAP, 2), "int_s12": num(r.int_s12, 4), "renew_share": num(a.renew_share.get(s), 3),
                "specificity_index": num(r.specificity_index, 3), "hedge_density": num(r.hedge_density, 2),
                "verbatim_carryover": num(r.verbatim_carryover, 3), "core_assured": bool(r.core_assured),
                "nic_code": _nic(r.nic_code) or None, "why": why(s) if s != sym else None,
                "distance": None if s == sym else num(d.get(s), 3),
                "risk_profile": {p: (num(pct.loc[s, p], 0) if s in pct.index else None) for p in PILLARS}}

    return {"sector": me_row.sector, "fy": fy, "cohort_size": int(len(cohort)), "pillars": list(PILLARS),
            "basis": basis, "note": note, "company": entry(sym), "peers": [entry(s) for s in near],
            "sector_median_grs": num(cohort.GRS.median(), 1)}


# ---------------------------------------------------------------- claims explorer
_HILITE = [("hedge", RE_HEDGE), ("puffery", RE_PUFF), ("aspiration", RE_ASPIRE)]


def _segments(text):
    marks = []
    for kind, rx in _HILITE:
        marks += [(m.start(), m.end(), kind) for m in rx.finditer(text)]
    marks.sort()
    out, pos = [], 0
    for s, e, kind in marks:
        if s < pos:
            continue
        if s > pos:
            out.append([text[pos:s], None])
        out.append([text[s:e], kind])
        pos = e
    if pos < len(text):
        out.append([text[pos:], None])
    return out


def claims_explorer(store, sym, fy, limit=400):
    s = store.sent[(store.sent.symbol == sym) & (store.sent.fy == fy) & (store.sent.claim_yes >= 0.5)]
    if not (store.grs[(store.grs.symbol == sym) & (store.grs.fy == fy)]).shape[0]:
        raise KeyError(f"No record for {sym} {fy}")
    fys = sorted(store.grs[store.grs.symbol == sym].fy, key=FY_ORDER.index)
    prev = fys[fys.index(fy) - 1] if fys.index(fy) > 0 else None
    prev_norms = set(store.sent[(store.sent.symbol == sym) & (store.sent.fy == prev)].norm) if prev else set()
    s = s.drop_duplicates("norm").head(limit)
    rows = []
    for t in s.itertuples():
        rows.append({"text": t.sentence[:600], "segments": _segments(t.sentence[:600]), "topic": t.topic,
                     "quantified": bool(t.quant), "baseline": bool(t.baseline), "has_year": bool(t.has_year),
                     "hedges": int(t.hedge), "puffery": int(t.puff), "aspirational": int(t.aspire),
                     "vague": bool(t.vague_lex), "specific": bool(t.specific_lex), "field": t.element[:80],
                     "carried_over": bool(prev and t.norm in prev_norms), "boilerplate": bool(t.n_firms >= 6),
                     "n_firms": int(t.n_firms)})
    topics = pd.Series([r["topic"] for r in rows]).value_counts().to_dict() if rows else {}
    return {"fy": fy, "previous_fy": prev, "total": len(rows), "topics": topics, "claims": rows,
            "summary": {"carried_over": sum(r["carried_over"] for r in rows), "boilerplate": sum(r["boilerplate"] for r in rows),
                        "quantified": sum(r["quantified"] for r in rows),
                        "with_hedge": sum(r["hedges"] > 0 for r in rows), "with_puffery": sum(r["puffery"] > 0 for r in rows)}}


# ---------------------------------------------------------------- what-if simulator
def whatif_features(store, sym, fy):
    """Slider metadata for every model input, with the company's current value and sector context."""
    g = _row(store.grs, sym, fy)
    peers_ = store.grs[(store.grs.fy == fy) & (store.grs.sector == g.sector)]
    out = []
    for f in store.features:
        lo, hi, mn, mx = store.feature_range[f]
        uniq = store.grs[f].dropna().unique()
        binary = set(np.unique(uniq)).issubset({0.0, 1.0})
        out.append({"feature": f, "description": store.desc[f], "pillar": PILLAR_OF[f],
                    "kind": "binary" if binary else "continuous",
                    "min": 0.0 if binary else num(min(lo, mn if mn >= 0 else lo), 4), "max": 1.0 if binary else num(max(hi, 1e-6), 4),
                    "current": num(g[f], 4), "sector_median": num(peers_[f].median(), 4),
                    "risk_direction": MONO.get(f, 0), "actionable": f in ACTION,
                    "action": ACTION_TEXT.get(f)})
    return out


def _clean_overrides(store, overrides):
    clean = {}
    for f, v in (overrides or {}).items():
        if f not in store.features:
            raise ValueError(f"Unknown feature '{f}'")
        if v is None:
            clean[f] = np.nan
            continue
        try:
            v = float(v)
        except (TypeError, ValueError):
            raise ValueError(f"Value for '{f}' must be a number")
        if not math.isfinite(v):
            raise ValueError(f"Value for '{f}' must be finite")
        _, _, mn, mx = store.feature_range[f]
        clean[f] = min(max(v, min(mn, 0.0)), max(mx, 1.0) * 10)  # generous clamp; tree models saturate anyway
    return clean


def simulate(store, sym, fy, overrides):
    g = _row(store.grs, sym, fy)
    overrides = _clean_overrides(store, overrides)
    x0 = store.grs[(store.grs.symbol == sym) & (store.grs.fy == fy)][store.features].astype(float).iloc[[0]]
    x1 = x0.copy()
    for f, v in overrides.items():
        x1[f] = v
    c = _contribs(store, pd.concat([x0, x1]))
    m0, m1 = float(c[0].sum()), float(c[1].sum())
    p_new = float(_sigmoid(_logit(g.GRS_prob) + (m1 - m0)))
    grs_new = float(g.GRS) if not overrides else _grs_from_prob(store, sym, fy, p_new)
    feats = []
    for i, f in enumerate(store.features):
        feats.append({"feature": f, "pillar": PILLAR_OF[f], "before": num(c[0, i]), "after": num(c[1, i]),
                      "value_before": num(x0[f].iloc[0]), "value_after": num(x1[f].iloc[0]), "changed": f in overrides})
    return {"symbol": sym, "fy": fy,
            "before": {"GRS": num(g.GRS, 1), "band": str(g.GRS_band), "probability": num(g.GRS_prob, 4),
                       "pillars": _pillar_sums(c[0, :-1], store.features)},
            "after": {"GRS": num(grs_new, 1), "band": band_of(grs_new), "probability": num(p_new, 4),
                      "pillars": _pillar_sums(c[1, :-1], store.features)},
            "delta_grs": num(grs_new - float(g.GRS), 1), "features": feats}


def remediation_path(store, sym, fy, max_steps=5):
    """Greedy counterfactual (the thesis method): repeatedly apply the single disclosure change that lowers
    the score most, until the filing drops below the triage threshold (or below 'Moderate' if already there)."""
    g = _row(store.grs, sym, fy)
    target = TRIAGE_GRS if g.GRS >= TRIAGE_GRS else 50
    x = store.grs[(store.grs.symbol == sym) & (store.grs.fy == fy)][store.features].astype(float).iloc[[0]]
    m0 = float(_contribs(store, x)[0].sum())
    l0 = _logit(g.GRS_prob)
    steps, grs_now = [], float(g.GRS)
    for _ in range(max_steps):
        if grs_now < target:
            break
        cands, rows = [], []
        for f, q in ACTION.items():
            cur = x[f].iloc[0]
            tgt = 1.0 if q is None else store.action_targets[f]
            if q is None and cur == 1:
                continue
            d = MONO.get(f, -1 if q is None else 0)
            if q is not None and not pd.isna(cur) and ((d > 0 and cur <= tgt) or (d < 0 and cur >= tgt)):
                continue
            xx = x.copy()
            xx[f] = tgt
            cands.append((f, cur, tgt))
            rows.append(xx)
        if not cands:
            break
        margins = _contribs(store, pd.concat(rows)).sum(axis=1)
        i = int(np.argmin(margins))
        f, cur, tgt = cands[i]
        p = float(_sigmoid(l0 + (float(margins[i]) - m0)))
        new = _grs_from_prob(store, sym, fy, p)
        if new >= grs_now - 0.05:  # no remaining change helps
            break
        x = rows[i]
        steps.append({"feature": f, "action": ACTION_TEXT[f], "pillar": PILLAR_OF[f], "from": num(cur, 4), "to": num(tgt, 4),
                      "grs_after": num(new, 1), "band_after": band_of(new), "delta": num(new - grs_now, 1)})
        grs_now = new
    return {"start_grs": num(g.GRS, 1), "start_band": str(g.GRS_band), "target_grs": target,
            "target_label": "below the High-risk triage threshold" if target == TRIAGE_GRS else "into the Low band",
            "reached": grs_now < target, "final_grs": num(grs_now, 1), "steps": steps}


# ---------------------------------------------------------------- market-wide views
def _flag_counts(store, fy):
    """Vectorised count of the hard red flags per filing, for the screener."""
    a = store.analysis[store.analysis.fy == fy].set_index("symbol")
    contra = store.claims[(store.claims.fy == fy) & (store.claims.status == "contradicted")].groupby("symbol").size()
    big_restate = a[["restate_s12", "restate_energy", "restate_water"]].abs().max(axis=1) >= math.log(1.10)
    ratio = _scale_outliers(store)
    ratio = ratio[ratio.index.get_level_values("fy") == fy].droplevel("fy")
    mis_scaled = ratio.reindex(a.index).abs().ge(3)
    n = (a.intensity_mismatch_flag.fillna(0).astype(int) + a.turnover_scale_error.fillna(0).astype(int) + mis_scaled.astype(int)
         + a.env_noncompliance.fillna(0).astype(int) + big_restate.astype(int)
         + contra.reindex(a.index).fillna(0).gt(0).astype(int))
    return n, contra.reindex(a.index).fillna(0).astype(int)


def market(store, fy=None):
    g = store.grs
    fys = sorted(g.fy.unique(), key=FY_ORDER.index)
    fy = fy or fys[-1]
    if fy not in fys:
        raise KeyError(f"No filings for {fy}")
    cur = g[g.fy == fy]
    prev_fy = fys[fys.index(fy) - 1] if fys.index(fy) > 0 else None
    prev = g[g.fy == prev_fy].set_index("symbol").GRS if prev_fy else pd.Series(dtype=float)
    a = store.analysis[store.analysis.fy == fy].set_index("symbol")
    flags, contra = _flag_counts(store, fy)
    top_driver = store.shap[store.shap.fy == fy].set_index("symbol")[store.features].astype(float).idxmax(axis=1)

    rows = []
    for r in cur.itertuples():
        d = None if r.symbol not in prev.index else num(r.GRS - prev[r.symbol], 1)
        rows.append({"symbol": r.symbol, "company": r.company, "sector": r.sector, "GRS": num(r.GRS, 1),
                     "band": str(r.GRS_band), "delta": d, "decoupled": None if pd.isna(r.DECOUPLED) else bool(r.DECOUPLED),
                     "gap": num(r.GAP, 2), "talk_z": num(r.TALK_z, 3), "walk_z": num(r.WALK_z, 3),
                     "top_driver": top_driver.get(r.symbol), "flags": int(flags.get(r.symbol, 0)),
                     "contradicted": int(contra.get(r.symbol, 0)), "assured": bool(r.core_assured),
                     "turnover_cr": num(a.turnover_cr.get(r.symbol), 0)})

    sectors = sorted(g.sector.dropna().unique())
    heat = []
    for s in sectors:
        cells = []
        for f in fys:
            c = g[(g.sector == s) & (g.fy == f)]
            cells.append({"fy": f, "n": int(len(c)),
                          "high_share": num(c.GRS.ge(TRIAGE_GRS).mean() * 100, 1) if len(c) else None,
                          "median_grs": num(c.GRS.median(), 1) if len(c) else None})
        heat.append({"sector": s, "cells": cells})

    band_mix = [{"fy": f, **{b: int((g[g.fy == f].GRS_band.astype(str) == b).sum()) for _, b in BANDS[::-1]}} for f in fys]

    movers = sorted([r for r in rows if r["delta"] is not None], key=lambda r: r["delta"])
    pil = store.pillar_shap[store.pillar_shap.fy == fy].merge(cur[["symbol", "sector"]], on="symbol")
    sector_profile = [{"sector": s, "n": int(len(d)), **{p: num(d[p].mean()) for p in PILLARS}}
                      for s, d in pil.groupby("sector")]

    tiles = {"filings": int(len(cur)), "companies": int(g.symbol.nunique()),
             "high_or_critical": int(cur.GRS.ge(TRIAGE_GRS).sum()),
             "decoupled_rate": num(cur.DECOUPLED.mean() * 100, 1),
             "assured_rate": num(cur.core_assured.mean() * 100, 1),
             "contradicted_claims": int(contra.sum()), "filings_with_flags": int((flags > 0).sum()),
             "restated_rate": num(a.restated_flag.mean() * 100, 1)}
    return {"fy": fy, "fys": fys, "previous_fy": prev_fy, "tiles": tiles, "rows": rows, "heatmap": heat,
            "band_mix": band_mix, "movers_up": movers[::-1][:10], "movers_down": movers[:10],
            "sector_profile": sector_profile, "pillars": list(PILLARS), "sectors": sectors}


def _resolve_symbol(store, raw):
    s = str(raw).strip().upper()
    syms = set(store.grs.symbol)
    if s in syms:
        return s
    alt = s.replace("&", "and").replace("AND", "and")  # M&M → MandM
    for cand in (alt, s.replace("&", "and")):
        if cand in syms:
            return cand
    by_name = store.grs[store.grs.company.str.upper() == s]
    return by_name.symbol.iloc[0] if not by_name.empty else None


def portfolio(store, holdings):
    if not isinstance(holdings, list) or not holdings:
        raise ValueError("Provide at least one holding")
    if len(holdings) > 500:
        raise ValueError("At most 500 holdings")
    g = store.grs
    latest = g.assign(_o=g.fy.map(FY_ORDER.index)).sort_values("_o").groupby("symbol").tail(1).set_index("symbol")
    resolved, unknown = {}, []
    for h in holdings:
        if not isinstance(h, dict):
            raise ValueError("Each holding must be an object with a symbol")
        sym = _resolve_symbol(store, h.get("symbol", ""))
        try:
            w = float(h.get("weight", 1) if h.get("weight") not in (None, "") else 1)
        except (TypeError, ValueError):
            raise ValueError(f"Weight for {h.get('symbol')} must be a number")
        if not math.isfinite(w) or w < 0:
            raise ValueError(f"Weight for {h.get('symbol')} must be zero or positive")
        if sym is None:
            unknown.append(str(h.get("symbol", "")).strip())
        else:
            resolved[sym] = resolved.get(sym, 0.0) + w
    total = sum(resolved.values())
    if not resolved or total <= 0:
        return {"holdings": [], "unknown": unknown, "weighted_grs": None, "band_exposure": {}, "sector_exposure": [],
                "universe_mean_grs": None, "flags_exposure": None}
    flag_cache = {}
    rows = []
    for sym, w in resolved.items():
        r = latest.loc[sym]
        if r.fy not in flag_cache:
            flag_cache[r.fy] = _flag_counts(store, r.fy)[0]
        rows.append({"symbol": sym, "company": r.company, "sector": r.sector, "fy": r.fy, "GRS": num(r.GRS, 1),
                     "band": str(r.GRS_band), "weight": num(w / total, 4), "raw_weight": num(w, 4),
                     "contribution": num(w / total * r.GRS, 2), "decoupled": None if pd.isna(r.DECOUPLED) else bool(r.DECOUPLED),
                     "flags": int(flag_cache[r.fy].get(sym, 0))})
    rows.sort(key=lambda r: -r["contribution"])
    df = pd.DataFrame(rows)
    band_exp = {b: num(df[df.band == b].weight.sum() * 100, 1) for _, b in BANDS[::-1]}
    sect = (df.groupby("sector").apply(lambda d: pd.Series({"weight": d.weight.sum(), "grs": (d.weight * d.GRS).sum() / d.weight.sum()
                                                            if d.weight.sum() else None}), include_groups=False)
            .reset_index().sort_values("weight", ascending=False))
    return {"holdings": rows, "unknown": unknown, "weighted_grs": num((df.weight * df.GRS).sum(), 1),
            "band_exposure": band_exp, "high_or_critical_weight": num(df[df.GRS >= TRIAGE_GRS].weight.sum() * 100, 1),
            "decoupled_weight": num(df[df["decoupled"].fillna(False).astype(bool)]["weight"].sum() * 100, 1),
            "flags_exposure": num(df[df["flags"] > 0]["weight"].sum() * 100, 1),
            "sector_exposure": [{"sector": r.sector, "weight": num(r.weight * 100, 1), "grs": num(r.grs, 1)} for r in sect.itertuples()],
            "universe_mean_grs": num(latest.GRS.mean(), 1)}


def methodology(store):
    m = store.metrics
    imp = store.shap[store.features].astype(float).abs().mean().sort_values(ascending=False)
    g = store.grs
    return {
        "models": m.get("models", {}),
        "permutation_test": m.get("permutation_test"),
        "temporal_holdout": m.get("temporal_holdout"),
        "ablation": m.get("ablation", {}),
        "grs_bands": m.get("grs_bands", {}),
        "lift_top_decile": m.get("lift_top_decile"),
        "triage_top20_recall": m.get("triage_top20_recall"),
        "persistence": m.get("persistence"),
        "external_validity": m.get("external_validity_broken_promise"),
        "calibration": m.get("calibration"),
        "counterfactuals": m.get("counterfactuals"),
        "shap_fold_stability": m.get("shap_fold_stability_spearman"),
        "explanation_agreement": m.get("explanation_agreement_kendall"),
        "global_importance": [{"feature": f, "pillar": PILLAR_OF[f], "description": store.desc[f], "mean_abs_shap": num(v)}
                              for f, v in imp.items()],
        "pillars": {p: fs for p, fs in PILLARS.items()},
        "coverage": {"filings": int(len(g)), "companies": int(g.symbol.nunique()), "sectors": int(g.sector.nunique()),
                     "by_fy": {f: int(n) for f, n in g.groupby("fy").size().items()}},
        "bands": [{"band": b, "from": c} for c, b in BANDS[::-1]],
    }
