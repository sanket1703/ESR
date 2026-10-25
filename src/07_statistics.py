"""Stage 3b — Core statistical analysis.

A  coverage                      F  correlation structure + VIF
B  disclosure trends             G  regressions (pooled OLS, firm+year FE, logit AME)
C  performance & assurance       H  within-firm effect of assurance on disclosure quality
D  sector heterogeneity          I  Benford's-law screening of environmental KPIs
E  decoupled vs not (univariate) J  numeric claim verification
                                 K  TALK vs WALK (the decoupling picture)

All key numbers are written to outputs/key_numbers.json (consumed by the MD report).
"""
import json
import os
import sys
import warnings

import numpy as np
import pandas as pd
import statsmodels.api as sm
import statsmodels.formula.api as smf
from linearmodels.panel import PanelOLS
from scipy import stats
from statsmodels.stats.multitest import multipletests
from statsmodels.stats.outliers_influence import variance_inflation_factor

sys.path.insert(0, os.path.dirname(__file__))
from common import FIG, FY_ORDER, PROCESSED, ROOT, TAB  # noqa: E402
from viz import AQUA, BLUE, DIVERGING, INK, INK2, MUTED, ORANGE, RED, SERIES, finish, plt  # noqa: E402

warnings.filterwarnings("ignore")
K = pd.read_parquet(PROCESSED / "kpi_panel.parquet")
T = pd.read_parquet(PROCESSED / "text_features.parquet")
A = pd.read_parquet(PROCESSED / "analysis_dataset.parquet")
CC = pd.read_parquet(PROCESSED / "claim_checks.parquet")  # not "C": would shadow patsy's C() in formulas
FEAT = pd.read_csv(PROCESSED / "feature_dictionary.csv", index_col=0).description.to_dict()
KT = K.merge(T, on=["symbol", "fy"], how="left")
KN = {}
FYS = ["FY22-23", "FY23-24", "FY24-25", "FY25-26"]
short = dict(zip(FY_ORDER, FYS))


def r(x, d=3):
    return None if x is None or (isinstance(x, float) and not np.isfinite(x)) else round(float(x), d)


def cliffs_delta(a, b):
    u = stats.mannwhitneyu(a, b, alternative="two-sided")
    return 2 * u.statistic / (len(a) * len(b)) - 1, u.pvalue


# ---------------------------------------------------------------- A. coverage
cov = K.groupby("fy").agg(filings=("symbol", "size"), firms=("symbol", "nunique"))
bal_firms = K.groupby("symbol").fy.nunique().loc[lambda s: s == 4].index
KN["coverage"] = {
    "filings_total": int(len(K)), "firms_total": int(K.symbol.nunique()), "balanced_panel_firms": int(len(bal_firms)),
    "filings_by_fy": {short[k]: int(v) for k, v in cov.filings.items()},
    "sectors": int(K.sector.nunique()), "text_sentences_env": None,
    "analysis_sample_filings": int(len(A)), "analysis_sample_firms": int(A.symbol.nunique()),
}
pd.crosstab(K.sector, K.fy.map(short), margins=True).to_csv(TAB / "T1_coverage_sector_year.csv")

# ---------------------------------------------------------------- B. disclosure trends
tr_cols = ["env_words", "n_claims", "claim_share", "specificity_index", "vagueness_ratio", "commitment_share",
           "commit_unquantified", "boilerplate_share", "verbatim_carryover", "baseline_share", "hedge_density", "puffery_density"]
trend = KT.groupby("fy")[tr_cols].median().T.rename(columns=short)
trend["kruskal_p"] = [stats.kruskal(*[g[c].dropna() for _, g in KT.groupby("fy")]).pvalue for c in tr_cols]
trend.to_csv(TAB / "T2_disclosure_trends_median.csv")
B = KT[KT.symbol.isin(bal_firms)]
paired = {}
for c in tr_cols:
    # features needing a prior year (e.g. verbatim_carryover) have no FY2022-23 column → reindex, then skip
    w = B.pivot_table(index="symbol", columns="fy", values=c).reindex(columns=FY_ORDER)[[FY_ORDER[0], FY_ORDER[-1]]].dropna()
    if len(w) > 30:
        st = stats.wilcoxon(w.iloc[:, 1], w.iloc[:, 0])
        paired[c] = {"n": int(len(w)), "median_first": r(w.iloc[:, 0].median()), "median_last": r(w.iloc[:, 1].median()),
                     "share_firms_increase": r((w.iloc[:, 1] > w.iloc[:, 0]).mean()), "wilcoxon_p": float(st.pvalue)}
pd.DataFrame(paired).T.to_csv(TAB / "T3_balanced_panel_paired_change.csv")
KN["disclosure_trends"] = {"median_by_fy": {c: {k: r(v) for k, v in trend.loc[c, FYS].items()} for c in tr_cols},
                           "balanced_panel_FY23_vs_FY26": paired}

fig, axs = plt.subplots(1, 4, figsize=(13, 3.2))
for ax, (c, lab) in zip(axs, [("env_words", "Environmental words per filing"), ("n_claims", "Environmental claims per filing"),
                              ("specificity_index", "Specificity index (share of claims)"), ("vagueness_ratio", "Vagueness ratio (share of claims)")]):
    g = B.groupby("fy")[c]
    med = g.median().reindex(FY_ORDER)
    lo = g.quantile(0.25).reindex(FY_ORDER)
    hi = g.quantile(0.75).reindex(FY_ORDER)
    ax.fill_between(FYS, lo, hi, color=BLUE, alpha=0.10, lw=0)
    ax.plot(FYS, med, color=BLUE, marker="o", markeredgecolor="#fcfcfb", markeredgewidth=2)
    ax.annotate(f"{med.iloc[-1]:,.2f}" if med.iloc[-1] < 10 else f"{med.iloc[-1]:,.0f}", (3, med.iloc[-1]),
                xytext=(6, 0), textcoords="offset points", va="center", color=INK, fontsize=9)
    ax.set_title(lab, fontsize=10)
    ax.tick_params(axis="x", labelsize=8)
    ax.set_ylim(bottom=0)
finish(fig, FIG / "F01_disclosure_trends.png", "Disclosure is growing faster than it is getting specific",
       f"Balanced panel of {len(bal_firms)} firms; line = median, band = interquartile range")

# ---------------------------------------------------------------- C. performance & assurance
perf = B.groupby("fy").agg(int_s12=("int_s12", "median"), int_energy=("int_energy", "median"), int_water=("int_water", "median"),
                           renew_share=("renew_share", "median"), waste_recovery=("waste_recovery", "median"),
                           share_intensity_falling=("dlog_int_s12", lambda s: (s.dropna() < 0).mean()),
                           kpi_completeness=("kpi_completeness", "mean"), scope3_disclosed=("scope3_disclosed", "mean"))
assur = K.groupby("fy").agg(core_assured=("core_assured", "mean"), core_assessed_or_assured=("core_assessed_or_assured", "mean"),
                            ghg_indep_assessed=("ghg_indep_assessed", "mean"), ghg_reasonable=("ghg_reasonable", "mean"),
                            revised=("revised", "mean"), intensity_mismatch_flag=("intensity_mismatch_flag", "mean"),
                            restated_s12_gt10=("restate_s12", lambda s: (np.exp(s.dropna()) - 1 > 0.10).mean()),
                            restated_energy_gt10=("restate_energy", lambda s: (np.exp(s.dropna()) - 1 > 0.10).mean()))
pd.concat([perf, assur], axis=1).T.rename(columns=short).to_csv(TAB / "T4_performance_assurance_trends.csv")
KN["performance_trends_balanced"] = {c: {short[k]: r(v, 4) for k, v in perf[c].items()} for c in perf}
KN["assurance_integrity_trends_all"] = {c: {short[k]: r(v, 4) for k, v in assur[c].items()} for c in assur}
dl = B[B.fy != FY_ORDER[0]].dlog_int_s12.dropna()
KN["intensity_change"] = {"median_annual_dlog": r(dl.median(), 4), "median_annual_pct": r((np.exp(dl.median()) - 1) * 100, 2),
                          "wilcoxon_p_vs_zero": float(stats.wilcoxon(dl).pvalue), "n": int(len(dl))}

fig, axs = plt.subplots(1, 2, figsize=(12, 3.6))
ax = axs[0]
x = np.arange(4)
for i, (c, lab) in enumerate([("core_assessed_or_assured", "BRSR Core assessed or assured"), ("ghg_indep_assessed", "GHG data independently assessed")]):
    v = assur[c].reindex(FY_ORDER).values * 100
    ax.bar(x + (i - 0.5) * 0.3, v, width=0.28, color=SERIES[i], label=lab)
    for xi, vi in zip(x, v):
        ax.text(xi + (i - 0.5) * 0.3, vi + 1, f"{vi:.0f}%", ha="center", fontsize=8, color=INK2)
ax.set_xticks(x, FYS)
ax.set_ylabel("% of filings")
ax.set_title("Assurance uptake along SEBI's glide path")
ax.legend(loc="upper left")
ax = axs[1]
hi_imp = B.groupby(["fy", "high_impact"]).int_s12.median().unstack().reindex(FY_ORDER)
for i, (col, lab) in enumerate([(1, "High-impact sectors"), (0, "Other sectors")]):
    idx = hi_imp[col] / hi_imp[col].iloc[0] * 100
    ax.plot(FYS, idx, color=SERIES[i], marker="o", markeredgecolor="#fcfcfb", markeredgewidth=2, label=lab)
    ax.annotate(f"{idx.iloc[-1]:.0f}", (3, idx.iloc[-1]), xytext=(6, 0), textcoords="offset points", va="center", fontsize=9)
ax.axhline(100, color=MUTED, lw=0.8)
ax.set_title("Median Scope 1+2 intensity, indexed (FY22-23 = 100)")
ax.set_ylabel("Index")
ax.legend(loc="lower left")
finish(fig, FIG / "F02_assurance_and_intensity.png", "Assurance is scaling; reported intensity is falling",
       f"Assurance: all filers. Intensity: tCO2e per ₹ crore turnover, balanced panel of {len(bal_firms)} firms")

# ---------------------------------------------------------------- D. sector heterogeneity
sec = KT[KT.sector != "Unclassified"].groupby("sector").agg(
    n=("symbol", "size"), vagueness=("vagueness_ratio", "median"), specificity=("specificity_index", "median"),
    boilerplate=("boilerplate_share", "median"), int_s12=("int_s12", "median"), assured=("core_assured", "mean")).sort_values("specificity")
sec.to_csv(TAB / "T5_sector_profile.csv")
kw = {}
for c in ["vagueness_ratio", "specificity_index", "boilerplate_share"]:
    groups = [g[c].dropna() for _, g in KT.groupby("sector")]
    h = stats.kruskal(*groups)
    n = sum(len(g) for g in groups)
    kw[c] = {"H": r(h.statistic, 1), "p": float(h.pvalue), "epsilon_sq": r(h.statistic / (n - 1), 3)}
    d, p = cliffs_delta(KT.loc[KT.high_impact == 1, c].dropna(), KT.loc[KT.high_impact == 0, c].dropna())
    kw[c]["high_vs_low_impact_cliffs_delta"] = r(d)
    kw[c]["high_vs_low_impact_p"] = float(p)
KN["sector_heterogeneity"] = kw

fig, axs = plt.subplots(1, 2, figsize=(12, 5.2), sharey=True)
ypos = np.arange(len(sec))
for ax, c, col, lab in [(axs[0], "specificity", BLUE, "Median specificity index"), (axs[1], "vagueness", ORANGE, "Median vagueness ratio")]:
    ax.hlines(ypos, 0, sec[c], color=col, lw=2)
    ax.scatter(sec[c], ypos, s=46, color=col, edgecolor="#fcfcfb", linewidth=2, zorder=3)
    ax.set_title(lab)
    ax.set_xlim(0, max(sec[c]) * 1.15)
    ax.grid(axis="y", visible=False)
axs[0].set_yticks(ypos, sec.index)
finish(fig, FIG / "F03_sector_specificity_vagueness.png", "How specifically each sector writes about the environment",
       "Claim-level shares, all filings FY22-23 to FY25-26; sectors sorted by specificity")

# ---------------------------------------------------------------- E. decoupled vs not
rows = []
for f in FEAT:
    a = A.loc[A.DECOUPLED == 1, f].dropna()
    b = A.loc[A.DECOUPLED == 0, f].dropna()
    if len(a) > 10 and len(b) > 10 and (a.nunique() > 1 or b.nunique() > 1):
        d, p = cliffs_delta(a, b)
        rows.append({"feature": f, "median_decoupled": a.median(), "median_other": b.median(), "mean_decoupled": a.mean(),
                     "mean_other": b.mean(), "n_decoupled": len(a), "n_other": len(b), "cliffs_delta": d, "p": p})
U = pd.DataFrame(rows)
U["q_bh"] = multipletests(U.p, method="fdr_bh")[1]
U = U.sort_values("cliffs_delta")
U.to_csv(TAB / "T6_univariate_decoupled_vs_other.csv", index=False)
KN["univariate"] = {row.feature: {"cliffs_delta": r(row.cliffs_delta), "q": float(row.q_bh), "mean_decoupled": r(row.mean_decoupled),
                                  "mean_other": r(row.mean_other)} for row in U.itertuples()}

fig, ax = plt.subplots(figsize=(8, 6.5))
colors = [RED if d > 0 else BLUE for d in U.cliffs_delta]
ax.barh(U.feature, U.cliffs_delta, color=colors, height=0.55)
for yi, (d, q) in enumerate(zip(U.cliffs_delta, U.q_bh)):
    ax.text(d + (0.01 if d >= 0 else -0.01), yi, ("***" if q < 0.001 else "**" if q < 0.01 else "*" if q < 0.05 else "n.s."),
            va="center", ha="left" if d >= 0 else "right", fontsize=8, color=INK2)
ax.axvline(0, color=MUTED, lw=0.8)
ax.set_xlim(U.cliffs_delta.min() * 1.3, U.cliffs_delta.max() * 1.3)  # room for significance marks
ax.set_xlabel("Cliff's delta (decoupled − other)   ← lower in decoupled   |   higher in decoupled →")
ax.grid(axis="y", visible=False)
finish(fig, FIG / "F04_univariate_effect_sizes.png", "Which risk features separate decoupled filings",
       f"Mann–Whitney tests, Benjamini–Hochberg FDR; n = {len(A):,} filings, {int(A.DECOUPLED.sum()):,} decoupled")

# ---------------------------------------------------------------- F. correlations + VIF
cm = A[list(FEAT) + ["GAP", "TALK_z", "WALK_z"]].corr(method="spearman")
cm.to_csv(TAB / "T7_spearman_correlations.csv")
fig, ax = plt.subplots(figsize=(10, 8.6))
im = ax.imshow(cm.values, cmap=DIVERGING, vmin=-1, vmax=1)
ax.set_xticks(range(len(cm)), cm.columns, rotation=90, fontsize=7.5)
ax.set_yticks(range(len(cm)), cm.index, fontsize=7.5)
ax.grid(False)
for i in range(len(cm)):
    for j in range(len(cm)):
        if abs(cm.values[i, j]) >= 0.4 and i != j:
            ax.text(j, i, f"{cm.values[i, j]:.1f}", ha="center", va="center", fontsize=6, color="#ffffff" if abs(cm.values[i, j]) > 0.7 else INK)
cb = fig.colorbar(im, ax=ax, shrink=0.6)
cb.outline.set_visible(False)
finish(fig, FIG / "F05_correlation_matrix.png", "Spearman correlations among risk features and the decoupling gap",
       "Values shown where |ρ| ≥ 0.4")
Xv = A[list(FEAT)].apply(lambda s: s.fillna(s.median())).astype(float)
Xv = Xv.loc[:, Xv.std() > 0]
Xc = sm.add_constant((Xv - Xv.mean()) / Xv.std())
vif = pd.Series([variance_inflation_factor(Xc.values, i) for i in range(1, Xc.shape[1])], index=Xv.columns, name="VIF")
vif.sort_values(ascending=False).to_csv(TAB / "T8_vif.csv")
KN["vif_max"] = {"feature": vif.idxmax(), "vif": r(vif.max(), 2)}

# ---------------------------------------------------------------- G. regressions
Z = A.copy()
for f in FEAT:
    Z[f] = Z[f].fillna(Z[f].median())
    if Z[f].std() > 0:
        Z[f] = (Z[f] - Z[f].mean()) / Z[f].std()
# regressors: drop prior-year-dependent features (undefined in FY22-23) and any constant column (singular Hessian)
core = [f for f in FEAT if f not in ("cross_year_sim", "verbatim_carryover", "restatement_max", "claim_contradiction_rate")
        and Z[f].nunique() > 1]
KN["regression_dropped_constant"] = [f for f in FEAT if Z[f].nunique() <= 1]
# high_impact is a deterministic function of sector → perfectly collinear with C(sector); omit it here
core_ols = [f for f in core if f != "high_impact"]
ols = smf.ols("GAP ~ " + " + ".join(core_ols) + " + C(sector) + C(fy)", data=Z).fit(cov_type="cluster", cov_kwds={"groups": Z.symbol.astype("category").cat.codes})
co = pd.DataFrame({"coef": ols.params, "se": ols.bse, "p": ols.pvalues}).loc[core_ols]
co.to_csv(TAB / "T9_ols_gap_std_coefs.csv")
Zp = Z.set_index(["symbol", Z.fy_idx.astype(int)])
tv = [f for f in core if Zp.groupby(level=0)[f].std().fillna(0).mean() > 0.01 and f not in ("high_impact",)]
fe = PanelOLS(Zp.GAP, Zp[tv], entity_effects=True, time_effects=True, drop_absorbed=True).fit(cov_type="clustered", cluster_entity=True)
fet = pd.DataFrame({"coef": fe.params, "se": fe.std_errors, "p": fe.pvalues})
fet.to_csv(TAB / "T10_panel_fe_gap.csv")
lg = smf.logit("DECOUPLED ~ " + " + ".join(core) + " + C(fy)", data=Z).fit(disp=0, cov_type="cluster", cov_kwds={"groups": Z.symbol.astype("category").cat.codes})
ame = lg.get_margeff(at="overall").summary_frame()
ame.to_csv(TAB / "T11_logit_ame.csv")
KN["regressions"] = {
    "ols": {"n": int(ols.nobs), "r2": r(ols.rsquared), "adj_r2": r(ols.rsquared_adj),
            "coefs": {k: {"b": r(v.coef), "p": float(v.p)} for k, v in co.iterrows()}},
    "panel_fe": {"n": int(fe.nobs), "entities": int(fe.entity_info["total"]), "r2_within": r(fe.rsquared_within),
                 "coefs": {k: {"b": r(v.coef), "p": float(v.p)} for k, v in fet.iterrows()}},
    "logit": {"n": int(lg.nobs), "pseudo_r2": r(lg.prsquared),
              "ame": {k: {"dydx": r(v["dy/dx"], 4), "p": float(v["Pr(>|z|)"])} for k, v in ame.iterrows()}},
}

fig, ax = plt.subplots(figsize=(8, 6.5))
co2 = co.sort_values("coef")
ax.errorbar(co2.coef, range(len(co2)), xerr=1.96 * co2.se, fmt="none", ecolor=MUTED, elinewidth=1.2, capsize=0)
ax.scatter(co2.coef, range(len(co2)), s=46, color=[RED if (c > 0 and p < 0.05) else BLUE if (c < 0 and p < 0.05) else MUTED for c, p in zip(co2.coef, co2.p)],
           edgecolor="#fcfcfb", linewidth=2, zorder=3)
ax.set_yticks(range(len(co2)), co2.index)
ax.axvline(0, color=MUTED, lw=0.8)
ax.set_xlabel("Standardised coefficient on GAP (95% CI, firm-clustered)")
ax.grid(axis="y", visible=False)
finish(fig, FIG / "F06_ols_coefficients.png", "Drivers of the talk–walk gap, holding sector and year fixed",
       f"Pooled OLS, n = {int(ols.nobs):,}, adj. R² = {ols.rsquared_adj:.2f}; red/blue = significant at 5%, grey = not")

# ---------------------------------------------------------------- H. assurance within-firm
H = KT[KT.fy.isin(FY_ORDER[1:])].copy()
H = H.set_index(["symbol", H.fy.map({f: i for i, f in enumerate(FY_ORDER)})])
res = {}
for y in ["specificity_index", "vagueness_ratio", "baseline_share", "boilerplate_share", "restatement_max",
          "intensity_mismatch", "kpi_completeness", "scope3_disclosed"]:
    d = H[[y, "core_assured", "log_turnover"]].dropna()
    if len(d) < 200:
        continue
    m = PanelOLS(d[y], d[["core_assured", "log_turnover"]], entity_effects=True, time_effects=True).fit(cov_type="clustered", cluster_entity=True)
    switchers = int((d.groupby(level=0).core_assured.nunique() > 1).sum())
    res[y] = {"beta_assured": r(m.params["core_assured"], 4), "se": r(m.std_errors["core_assured"], 4),
              "p": float(m.pvalues["core_assured"]), "n": int(m.nobs), "switching_firms": switchers, "outcome_mean": r(d[y].mean(), 4)}
pd.DataFrame(res).T.to_csv(TAB / "T12_assurance_within_firm.csv")
KN["assurance_within_firm"] = res

# ---------------------------------------------------------------- I. Benford
BEN = np.log10(1 + 1 / np.arange(1, 10))
kpis = ["scope1_CY", "scope2_CY", "energy_CY", "water_wd_CY", "water_cons_CY", "waste_gen_CY"]
def first_digits(df):
    v = df[kpis].values.ravel()
    v = v[np.isfinite(v) & (v >= 1)]
    return (v / 10 ** np.floor(np.log10(v))).astype(int).clip(1, 9)
ben = {}
for name, sub in [("all", K)] + [(short[f], K[K.fy == f]) for f in FY_ORDER] + [("assured", K[K.core_assured == 1]), ("not_assured", K[(K.core_assured == 0) & (K.fy != FY_ORDER[0])])]:
    d = first_digits(sub)
    obs = np.bincount(d, minlength=10)[1:]
    chi = stats.chisquare(obs, BEN * obs.sum())
    ben[name] = {"n": int(obs.sum()), "mad": r(np.abs(obs / obs.sum() - BEN).mean(), 4), "chi2": r(chi.statistic, 1), "p": float(chi.pvalue),
                 "observed": [r(x, 4) for x in obs / obs.sum()]}
KN["benford"] = ben
fig, ax = plt.subplots(figsize=(7.5, 3.6))
ax.bar(np.arange(1, 10), ben["all"]["observed"], width=0.55, color=BLUE, label="Observed (6 environmental KPIs)")
ax.plot(np.arange(1, 10), BEN, color=ORANGE, marker="o", markeredgecolor="#fcfcfb", markeredgewidth=2, label="Benford expected")
ax.set_xticks(range(1, 10))
ax.set_xlabel("Leading digit")
ax.set_ylabel("Share")
ax.legend()
ax.grid(axis="x", visible=False)
finish(fig, FIG / "F07_benford.png", "Reported environmental KPIs broadly follow Benford's law",
       f"n = {ben['all']['n']:,} values; MAD = {ben['all']['mad']:.4f} (Nigrini: <0.006 close, >0.015 non-conformity)")

# ---------------------------------------------------------------- J. claim verification
cv = CC.groupby(["topic_num", "status"]).size().unstack(fill_value=0)
cv.to_csv(TAB / "T13_claim_verification.csv")
chk = CC[CC.status != "not checkable"]
KN["claim_verification"] = {"numeric_reduction_claims": int(len(CC)), "checkable": int(len(chk)),
                            "contradicted": int((chk.status == "contradicted").sum()),
                            "contradiction_rate": r((chk.status == "contradicted").mean()),
                            "firms_with_contradiction": int(chk[chk.status == "contradicted"].symbol.nunique()),
                            "by_topic": {k: {kk: int(vv) for kk, vv in v.items()} for k, v in cv.T.to_dict().items()}}
chk[chk.status == "contradicted"].sort_values("claimed_pct", ascending=False)[
    ["symbol", "fy", "topic_num", "claimed_pct", "actual_dlog_abs", "actual_dlog_int", "sentence"]].head(40).to_csv(TAB / "T14_contradicted_claims_examples.csv", index=False)

# ---------------------------------------------------------------- K. TALK vs WALK
rho = stats.spearmanr(A.TALK_z, A.WALK_z)
by_sec = A.groupby("sector").apply(lambda d: stats.spearmanr(d.TALK_z, d.WALK_z).statistic if len(d) > 30 else np.nan).dropna()
KN["talk_walk"] = {"spearman_rho": r(rho.statistic), "p": float(rho.pvalue), "n": int(len(A)),
                   "rho_by_sector": {k: r(v) for k, v in by_sec.sort_values().items()},
                   "decoupled_share": r(A.DECOUPLED.mean()),
                   "broken_promise_rate": r(A.BROKEN_PROMISE.mean()), "broken_promise_n": int(A.BROKEN_PROMISE.notna().sum())}
fig, ax = plt.subplots(figsize=(7, 6))
nd = A[A.DECOUPLED == 0]
dd = A[A.DECOUPLED == 1]
ax.scatter(nd.WALK_z, nd.TALK_z, s=10, color=BLUE, alpha=0.35, lw=0, label="Other filings")
ax.scatter(dd.WALK_z, dd.TALK_z, s=12, color=ORANGE, alpha=0.7, lw=0, label="Decoupled (top-20% gap)")
lim = 3.5
ax.plot([-lim, lim], [-lim, lim], color=MUTED, lw=0.8)
ax.axhline(0, color=MUTED, lw=0.6)
ax.axvline(0, color=MUTED, lw=0.6)
ax.set_xlim(-lim, lim)
ax.set_ylim(-lim, lim)
ax.set_xlabel("WALK — sector-relative environmental performance (z)")
ax.set_ylabel("TALK — sector-relative green narrative (z)")
ax.text(-3.3, 3.2, "Talks green,\nperforms worse", fontsize=9, color=INK2, va="top")
ax.text(3.3, -3.2, "Performs better,\ntalks less", fontsize=9, color=INK2, ha="right")
ax.legend(loc="lower left")
finish(fig, FIG / "F08_talk_vs_walk.png", "Green talk is almost unrelated to green performance",
       f"Spearman ρ = {rho.statistic:.2f} (n = {len(A):,}); diagonal = talk matches walk")

KN["coverage"]["text_sentences_env"] = int(pd.read_parquet(ROOT / "data" / "interim" / "sentences.parquet", columns=["fy"]).shape[0])

# ---------------------------------------------------------------- L. claim-level pooled shares
import importlib  # noqa: E402
_tf = importlib.import_module("04_text_features")
SN = _tf.lexical_tags(pd.read_parquet(ROOT / "data" / "interim" / "sentences.parquet"))
cl = SN[(SN.claim_yes >= 0.5) & SN.env_kw]
cm_ = SN[SN.commit_yes >= 0.5]
KN["claim_level"] = {
    "env_claims": int(len(cl)), "specific_share": r(cl.specific_lex.mean(), 4), "vague_share": r(cl.vague_lex.mean(), 4),
    "baseline_share": r(cl.baseline.mean(), 4), "quantified_with_unit_share": r(cl.quant.mean(), 4),
    "by_fy": {short[f]: {"n": int(len(g)), "specific": r(g.specific_lex.mean(), 4), "vague": r(g.vague_lex.mean(), 4)}
              for f, g in cl.groupby("fy")},
    "commitment_sentences": int(len(cm_)), "commitments_no_number_no_year": r((~cm_.quant & ~cm_.has_year).mean(), 4),
}
json.dump(KN, open(ROOT / "outputs" / "key_numbers.json", "w"), indent=2, default=float)
print(json.dumps({k: KN[k] for k in ["coverage", "talk_walk", "claim_verification", "intensity_change", "vif_max"]}, indent=1, default=float))
print(U[["feature", "cliffs_delta", "q_bh"]].to_string())
print(co.round(3).to_string())
print(pd.DataFrame(res).T.to_string())
