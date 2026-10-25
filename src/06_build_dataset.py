"""Stage 3a — Analysis dataset and the greenwashing-risk labels.

There is no public, human-coded greenwashing label for BRSR. We therefore build
labels from *observable* data, following the decoupling definition of greenwashing
(Delmas & Burbano, 2011) and its standard empirical operationalisation as
"disclosure score minus performance score" (e.g. Yu, Van Luu & Chen, 2020;
Zeng et al., 2025):

  TALK  — how green the narrative sounds   (claim share, commitment share,
          opportunity tone, claim volume, GHG-project claim) — sector-year z
  WALK  — how green the tagged numbers are (−emission/energy/water intensity,
          renewable share, waste recovery, −YoY intensity change) — sector-year z
  GAP   = TALK − WALK ;   DECOUPLED = top quintile of GAP within fiscal year

Label B (forward, used only for external validation):
  BROKEN_PROMISE(t) = firm claims a GHG-reduction project / GHG commitment at t
                      AND its emission intensity rises at t+1 by more than its
                      sector's median change.

The risk FEATURES fed to the model deliberately exclude every TALK and WALK input,
so the model must learn the gap from HOW firms write and report, not from WHAT
the label is made of.
"""
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(__file__))
from common import FY_ORDER, PROCESSED  # noqa: E402

K = pd.read_parquet(PROCESSED / "kpi_panel.parquet")
T = pd.read_parquet(PROCESSED / "text_features.parquet")
D = K.merge(T, on=["symbol", "fy"], how="inner")


def rz(s):  # robust z within group
    med = s.median()
    mad = (s - med).abs().median() * 1.4826
    return (s - med) / mad if mad > 0 else (s - s.mean()) / (s.std() or 1)


grp = [D.sector, D.fy]
D["log_claims"] = np.log1p(D.n_claims)
talk_cols = ["claim_share", "commitment_share", "opportunity_tone", "log_claims"]
for c in talk_cols:
    D[f"zt_{c}"] = D[c].groupby(grp).transform(rz).clip(-4, 4)
D["TALK"] = D[[f"zt_{c}" for c in talk_cols]].mean(axis=1) + 0.5 * (D.ghg_project_claimed.fillna(0) - 0.5)

walk_parts = pd.DataFrame({
    "w_int_s12": -D.z_int_s12, "w_int_energy": -D.z_int_energy, "w_int_water": -D.z_int_water,
    "w_renew": D.z_renew_share, "w_waste": D.z_waste_recovery, "w_trend": -D.z_dlog_int_s12,
}).clip(-4, 4)
D = pd.concat([D, walk_parts], axis=1)
D["WALK"] = walk_parts.mean(axis=1).where(walk_parts.notna().sum(axis=1) >= 3)

# analysis sample: needs a narrative with ≥3 environmental claims and a computable WALK
S = D[(D.n_claims >= 3) & D.WALK.notna() & D.TALK.notna()].copy()
S["TALK_z"] = S.TALK.groupby(S.fy).transform(lambda s: (s - s.mean()) / s.std())
S["WALK_z"] = S.WALK.groupby(S.fy).transform(lambda s: (s - s.mean()) / s.std())
S["GAP"] = S.TALK_z - S.WALK_z
S["DECOUPLED"] = (S.GAP >= S.GAP.groupby(S.fy).transform(lambda s: s.quantile(0.8))).astype(int)

# Robustness label: size-adjusted WALK. Intensity per ₹ turnover mechanically favours high-revenue firms
# (ρ(WALK, log turnover) ≈ 0.35), so we also judge performance against similar-sized peers:
# WALK_SA = WALK_z minus the median WALK_z of same-year filers in the same turnover decile (non-parametric;
# a linear residual over-corrects because the size–performance relation is non-linear).
S["size_decile"] = S.groupby("fy").log_turnover.transform(lambda s: pd.qcut(s.rank(method="first"), 10, labels=False))
r = S.WALK_z - S.groupby(["fy", "size_decile"]).WALK_z.transform("median")
S["WALK_SA"] = r.groupby(S.fy).transform(lambda s: (s - s.mean()) / s.std())
S["GAP_SA"] = S.TALK_z - S.WALK_SA
S["DECOUPLED_SA"] = (S.GAP_SA >= S.GAP_SA.groupby(S.fy).transform(lambda s: s.quantile(0.8))).astype(int)

# ---- forward label B -------------------------------------------------------------
nxt = D[["symbol", "fy_idx", "dlog_int_s12", "z_dlog_int_s12"]].copy()
nxt["fy_idx"] -= 1
S = S.merge(nxt.rename(columns={"dlog_int_s12": "dlog_int_next", "z_dlog_int_s12": "z_dlog_next"}),
            on=["symbol", "fy_idx"], how="left")
green_claimer = (S.ghg_project_claimed == 1) | (S.topic_ghg_share > 0.2)
S["BROKEN_PROMISE"] = np.where(S.z_dlog_next.notna() & green_claimer,
                               ((S.dlog_int_next > 0) & (S.z_dlog_next > 0)).astype(float), np.nan)

# ---- model feature set (no TALK / WALK inputs) --------------------------------------
FEATURES = {
    # linguistic quality of claims
    "vagueness_ratio": "Share of environmental claims that are hedged/aspirational/puffed and unquantified",
    "specificity_index": "Share of claims carrying number+unit, or number anchored to a date/baseline",
    "cb_specificity": "ClimateBERT specificity: share of claims classified specific",
    "hedge_density": "Hedging words per 100 claim words",
    "puffery_density": "Puffery / unqualified superlatives per 100 claim words",
    "aspiration_density": "Aspirational ('strive', 'journey', 'committed to') words per 100 claim words",
    "commit_unquantified": "Share of commitments with no number and no target year",
    "baseline_share": "Share of claims that state a baseline/comparison",
    # cross-year / cross-firm consistency
    "cross_year_sim": "Embedding cosine similarity to own previous-year narrative",
    "verbatim_carryover": "Share of sentences copied verbatim from own previous year",
    "boilerplate_share": "Share of sentences found verbatim in ≥6 companies' filings the same year",
    # data integrity
    "intensity_mismatch": "|log10(reported ÷ recomputed intensity)| off a power of ten",
    "restatement_max": "Largest |log change| between prior-year value restated now and originally filed",
    "benford_mad": "Nigrini MAD of first digits of all numeric facts vs Benford",
    "kpi_completeness": "Share of 6 core environmental KPIs reported (non-zero)",
    "scope3_disclosed": "Scope 3 emissions disclosed",
    "turnover_scale_error": "Turnover XBRL-tagged in the wrong unit scale (₹ lakh/crore as ₹), detected against revenue fields",
    "claim_contradiction_rate": "Share of checkable % reduction claims contradicted by own XBRL data",
    # assurance
    "core_assured": "BRSR Core independently assured",
    "ghg_indep_assessed": "GHG data independently assessed/assured",
    # controls
    "log_turnover": "log10 turnover (₹ crore) — size control",
    "high_impact": "High-impact sector (oil & gas, cement, metals, power, chemicals, paper, textiles)",
}
S.attrs["features"] = FEATURES
S.to_parquet(PROCESSED / "analysis_dataset.parquet")
pd.Series(FEATURES).rename("description").to_csv(PROCESSED / "feature_dictionary.csv")
print("analysis sample:", S.shape, "firms:", S.symbol.nunique())
print(S.groupby("fy").agg(n=("symbol", "size"), decoupled=("DECOUPLED", "mean"),
                          broken_n=("BROKEN_PROMISE", "count"), broken=("BROKEN_PROMISE", "mean")).round(3))
print("corr(TALK,WALK)", S[["TALK", "WALK"]].corr().iloc[0, 1].round(3))
