"""Stage 3c — Greenwashing Risk Score (GRS): explainable ensemble + full xAI audit.

Models (firm-grouped 5-fold CV so no company appears in both train and test):
  * XGBoost, monotone-constrained  (the production GRS — directionally defensible)
  * XGBoost, unconstrained         (does the constraint cost accuracy?)
  * Explainable Boosting Machine    (glass-box GAM, Lou et al. 2013 / InterpretML)
  * Logistic regression            (transparent linear baseline)
  * Size+verbosity baseline        (is it just big, wordy filers?)

Validation: bootstrap CIs (firm-cluster), label-permutation test, temporal
hold-out (train ≤FY24-25 → test FY25-26), feature-pillar ablation, and external
validity against the FORWARD "broken promise" label never used in training.

xAI: SHAP (TreeExplainer) global / beeswarm / dependence / interaction / local
waterfalls; cross-method agreement (SHAP vs EBM vs permutation vs logit);
SHAP stability across folds; deletion-based faithfulness; actionable
counterfactuals.
"""
import json
import os
import sys
import warnings

import numpy as np
import pandas as pd
import shap
from interpret.glassbox import ExplainableBoostingClassifier
from scipy import stats
from sklearn.calibration import calibration_curve
from sklearn.impute import SimpleImputer
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from xgboost import XGBClassifier

sys.path.insert(0, os.path.dirname(__file__))
from common import FIG, FY_ORDER, PROCESSED, ROOT, TAB  # noqa: E402
from viz import BLUE, DIVERGING, INK, INK2, MUTED, ORANGE, RED, SERIES, finish, plt  # noqa: E402

warnings.filterwarnings("ignore")
RNG = np.random.default_rng(42)
A = pd.read_parquet(PROCESSED / "analysis_dataset.parquet").reset_index(drop=True)
FEAT = list(pd.read_csv(PROCESSED / "feature_dictionary.csv", index_col=0).index)
X = A[FEAT].astype(float)
y = A.DECOUPLED.values
groups = A.symbol.values
M = {}

MONO = {"vagueness_ratio": 1, "specificity_index": -1, "cb_specificity": -1, "hedge_density": 1, "puffery_density": 1,
        "aspiration_density": 1, "commit_unquantified": 1, "baseline_share": -1, "boilerplate_share": 1,
        "intensity_mismatch": 1, "restatement_max": 1, "claim_contradiction_rate": 1, "core_assured": -1,
        "ghg_indep_assessed": -1, "kpi_completeness": -1, "turnover_scale_error": 1}
PILLARS = {
    "Linguistic quality": ["vagueness_ratio", "specificity_index", "cb_specificity", "hedge_density", "puffery_density",
                           "aspiration_density", "commit_unquantified", "baseline_share"],
    "Consistency": ["cross_year_sim", "verbatim_carryover", "boilerplate_share"],
    "Data integrity": ["intensity_mismatch", "restatement_max", "benford_mad", "kpi_completeness", "scope3_disclosed",
                       "turnover_scale_error", "claim_contradiction_rate"],
    "Assurance": ["core_assured", "ghg_indep_assessed"],
    "Controls": ["log_turnover", "high_impact"],
}
XGB_PARAMS = dict(n_estimators=500, max_depth=3, learning_rate=0.03, subsample=0.8, colsample_bytree=0.8,
                  min_child_weight=5, reg_lambda=2.0, eval_metric="logloss", n_jobs=4, random_state=42)
# Model choice (by firm-grouped CV, T15): imposing the hypothesised monotone directions costs ~0.07 AUC
# because the data contradict several priors (e.g. specificity, text carry-over). The GRS therefore uses
# the unconstrained model; the theory-monotone variant is reported as a sensitivity result.
GRS_MONO = False


def xgb(mono=True, cols=FEAT, **kw):
    p = dict(XGB_PARAMS, **kw)
    if mono:
        p["monotone_constraints"] = tuple(MONO.get(c, 0) for c in cols)
    return XGBClassifier(**p)


def logit():
    return make_pipeline(SimpleImputer(strategy="median", add_indicator=True), StandardScaler(), LogisticRegression(C=0.5, max_iter=5000))


def ebm():
    # pandas output keeps feature names through the imputer, so EBM term names match FEAT
    return make_pipeline(SimpleImputer(strategy="median", keep_empty_features=True).set_output(transform="pandas"),
                         ExplainableBoostingClassifier(interactions=5, random_state=42, n_jobs=4))


CV = list(StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=42).split(X, y, groups))


def oof(make, cols=FEAT, Xd=None, yd=None):
    Xd = X if Xd is None else Xd
    yd = y if yd is None else yd
    p = np.zeros(len(Xd))
    for tr, te in CV:
        m = make()
        m.fit(Xd.iloc[tr][cols], yd[tr])
        p[te] = m.predict_proba(Xd.iloc[te][cols])[:, 1]
    return p


def cluster_boot(pred, yy=y, g=groups, n=500):
    firms = np.unique(g)
    idx = {f: np.where(g == f)[0] for f in firms}
    aucs, aps = [], []
    for _ in range(n):
        s = np.concatenate([idx[f] for f in RNG.choice(firms, len(firms))])
        if yy[s].min() == yy[s].max():
            continue
        aucs.append(roc_auc_score(yy[s], pred[s]))
        aps.append(average_precision_score(yy[s], pred[s]))
    return np.percentile(aucs, [2.5, 97.5]), np.percentile(aps, [2.5, 97.5]), np.array(aucs)


# ---------------------------------------------------------------- 1. model comparison
preds = {
    "XGBoost — GRS": oof(lambda: xgb(mono=False)),
    "XGBoost, theory-monotone": oof(lambda: xgb(mono=True)),
    "Explainable Boosting Machine": oof(ebm),
    "Logistic regression": oof(logit),
    "Baseline: size + verbosity": oof(logit, cols=["log_turnover", "env_words"], Xd=A.assign(env_words=np.log1p(A.env_words))),
}
perf = {}
boots = {}
for k, p in preds.items():
    ci_auc, ci_ap, b = cluster_boot(p)
    boots[k] = b
    perf[k] = {"auc": roc_auc_score(y, p), "auc_ci": ci_auc.tolist(), "pr_auc": average_precision_score(y, p),
               "pr_auc_ci": ci_ap.tolist(), "brier": brier_score_loss(y, p), "base_rate": float(y.mean())}
PT = pd.DataFrame(perf).T
PT.to_csv(TAB / "T15_model_comparison.csv")
M["models"] = {k: {kk: (np.round(vv, 4).tolist() if isinstance(vv, (list, np.ndarray)) else round(float(vv), 4)) for kk, vv in v.items()} for k, v in perf.items()}
gkey = "XGBoost — GRS"
p_grs = preds[gkey]
d = boots[gkey][:min(len(boots[gkey]), len(boots["Logistic regression"]))] - boots["Logistic regression"][:min(len(boots[gkey]), len(boots["Logistic regression"]))]
M["delta_auc_grs_vs_logit_ci"] = np.percentile(d, [2.5, 97.5]).round(4).tolist()
print(PT.round(3))

# ---------------------------------------------------------------- 2. permutation test
null = []
for i in range(100):
    yp = RNG.permutation(y)
    p = oof(lambda: xgb(GRS_MONO, n_estimators=200), yd=yp)
    null.append(roc_auc_score(yp, p))
M["permutation_test"] = {"null_auc_mean": round(float(np.mean(null)), 4), "null_auc_95pct": round(float(np.percentile(null, 95)), 4),
                         "observed_auc": round(float(perf[gkey]["auc"]), 4), "p_value": float((np.sum(np.array(null) >= perf[gkey]["auc"]) + 1) / (len(null) + 1))}

# ---------------------------------------------------------------- 3. temporal hold-out
tr = A.fy.isin(FY_ORDER[:3]).values
te = (A.fy == FY_ORDER[3]).values
mt = xgb(GRS_MONO).fit(X[tr], y[tr])
pt = mt.predict_proba(X[te])[:, 1]
M["temporal_holdout"] = {"train": "FY22-23..FY24-25", "test": "FY25-26", "n_train": int(tr.sum()), "n_test": int(te.sum()),
                         "auc": round(roc_auc_score(y[te], pt), 4), "pr_auc": round(average_precision_score(y[te], pt), 4)}

# ---------------------------------------------------------------- 4. pillar ablation
abl = {}
for pil, cols in PILLARS.items():
    keep = [c for c in FEAT if c not in cols]
    p = oof(lambda: xgb(GRS_MONO, cols=keep), cols=keep)
    only = oof(lambda: xgb(GRS_MONO, cols=cols), cols=cols)
    abl[pil] = {"auc_without": roc_auc_score(y, p), "delta_auc": roc_auc_score(y, p) - perf[gkey]["auc"], "auc_alone": roc_auc_score(y, only)}
M["ablation"] = {k: {kk: round(vv, 4) for kk, vv in v.items()} for k, v in abl.items()}
pd.DataFrame(abl).T.to_csv(TAB / "T16_pillar_ablation.csv")

# ---------------------------------------------------------------- 5. final model + SHAP
final = xgb(GRS_MONO).fit(X, y)
expl = shap.TreeExplainer(final)
sv = expl(X)
S = pd.DataFrame(sv.values, columns=FEAT)
imp = S.abs().mean().sort_values(ascending=False)
imp.rename("mean_abs_shap").to_csv(TAB / "T17_shap_global.csv")
M["shap_global_top"] = imp.head(10).round(4).to_dict()

fig, ax = plt.subplots(figsize=(8, 6.5))
top = imp.iloc[::-1]
pil_of = {c: p for p, cs in PILLARS.items() for c in cs}
pil_col = {p: SERIES[i] for i, p in enumerate(PILLARS)}
ax.barh(top.index, top.values, color=[pil_col[pil_of[c]] for c in top.index], height=0.55)
from matplotlib.patches import Patch  # noqa: E402
ax.legend(handles=[Patch(color=ccol, label=p) for p, ccol in pil_col.items()], loc="lower right", title="Pillar", title_fontsize=9)
ax.set_xlabel("Mean |SHAP value| (log-odds)")
ax.grid(axis="y", visible=False)
finish(fig, FIG / "F09_shap_global.png", "What drives the Greenwashing Risk Score",
       "GRS model (XGBoost), TreeSHAP over all analysis filings")

order = imp.index[:15]
fig, ax = plt.subplots(figsize=(9, 6.5))
for i, f in enumerate(order[::-1]):
    v = S[f].values
    xv = X[f].values
    rank = pd.Series(xv).rank(pct=True).values
    jitter = RNG.normal(0, 0.08, len(v))
    ok = ~np.isnan(xv)
    ax.scatter(v[~ok], i + jitter[~ok], s=5, color=MUTED, alpha=0.4, lw=0)
    sc = ax.scatter(v[ok], i + jitter[ok], s=5, c=rank[ok], cmap=DIVERGING, vmin=0, vmax=1, alpha=0.6, lw=0)
ax.set_yticks(range(len(order)), order[::-1])
ax.axvline(0, color=MUTED, lw=0.8)
ax.set_xlabel("SHAP value (impact on log-odds of decoupling)")
ax.grid(axis="y", visible=False)
cb = fig.colorbar(sc, ax=ax, shrink=0.5, ticks=[0, 1])
cb.ax.set_yticklabels(["low", "high"])
cb.set_label("Feature value (percentile)", color=INK2)
cb.outline.set_visible(False)
finish(fig, FIG / "F10_shap_beeswarm.png", "Direction and spread of each feature's effect",
       "Each dot is one filing; grey = feature missing (e.g. no prior year)")

fig, axs = plt.subplots(2, 3, figsize=(13, 7))
for ax, f in zip(axs.ravel(), imp.index[:6]):
    ok = X[f].notna()
    ax.scatter(X.loc[ok, f], S.loc[ok, f], s=6, color=BLUE, alpha=0.35, lw=0)
    xs = X.loc[ok, f].values
    if len(np.unique(xs)) > 10:
        from statsmodels.nonparametric.smoothers_lowess import lowess
        lw = lowess(S.loc[ok, f].values, xs, frac=0.3)
        ax.plot(lw[:, 0], lw[:, 1], color=ORANGE, lw=2)
    ax.axhline(0, color=MUTED, lw=0.8)
    ax.set_title(f, fontsize=10)
    ax.set_ylabel("SHAP")
finish(fig, FIG / "F11_shap_dependence.png", "How risk changes along each top feature",
       "SHAP dependence plots; orange = LOWESS trend")

# interactions
sub = X.sample(min(1500, len(X)), random_state=1)
iv = expl.shap_interaction_values(sub)
ia = np.abs(iv).mean(0)
np.fill_diagonal(ia, 0)
pairs = sorted([(ia[i, j], FEAT[i], FEAT[j]) for i in range(len(FEAT)) for j in range(i + 1, len(FEAT))], reverse=True)[:8]
M["shap_top_interactions"] = [{"a": a, "b": b, "mean_abs": round(float(v) * 2, 4)} for v, a, b in pairs]
main_eff = np.abs(np.array([iv[:, i, i] for i in range(len(FEAT))])).mean(1).sum()
M["interaction_share_of_attribution"] = round(float(ia.sum() / (ia.sum() + main_eff)), 4)

# ---------------------------------------------------------------- 6. explanation agreement & stability
e = ebm().fit(X, y)
eb = e[-1]
ebm_imp = pd.Series(eb.term_importances(), index=eb.term_names_)
ebm_imp = ebm_imp[[t for t in ebm_imp.index if " & " not in t]].reindex(FEAT).fillna(0)
lr = logit().fit(X, y)
lr_imp = pd.Series(np.abs(lr[-1].coef_[0][:len(FEAT)]), index=FEAT)
pi_vals = np.zeros(len(FEAT))
for trn, tst in CV:
    m = xgb(GRS_MONO).fit(X.iloc[trn], y[trn])
    pi_vals += permutation_importance(m, X.iloc[tst], y[tst], scoring="roc_auc", n_repeats=5, random_state=0).importances_mean
perm_imp = pd.Series(pi_vals / len(CV), index=FEAT)
R = pd.DataFrame({"SHAP": imp.reindex(FEAT), "EBM": ebm_imp, "Permutation": perm_imp, "Logit |β|": lr_imp})
R.to_csv(TAB / "T18_importance_by_method.csv")
agree = R.corr(method="kendall")
agree.to_csv(TAB / "T19_explanation_agreement_kendall.csv")
M["explanation_agreement_kendall"] = agree.round(3).to_dict()
top5 = {c: set(R[c].nlargest(5).index) for c in R}
M["top5_consensus"] = sorted(set.intersection(*top5.values()))
fold_imp = []
for trn, tst in CV:
    m = xgb(GRS_MONO).fit(X.iloc[trn], y[trn])
    fold_imp.append(np.abs(shap.TreeExplainer(m)(X.iloc[tst]).values).mean(0))
fi = np.array(fold_imp)
rhos = [stats.spearmanr(fi[i], fi[j]).statistic for i in range(5) for j in range(i + 1, 5)]
M["shap_fold_stability_spearman"] = {"mean": round(float(np.mean(rhos)), 4), "min": round(float(np.min(rhos)), 4)}

# ---------------------------------------------------------------- 7. faithfulness (deletion test)
def deletion_curve(order_fn, kmax=10):
    out = []
    for k in range(kmax + 1):
        p = np.zeros(len(X))
        for trn, tst in CV:
            m = xgb(GRS_MONO).fit(X.iloc[trn], y[trn])
            Xt = X.iloc[tst].copy()
            for c in order_fn()[:k]:
                Xt[c] = X.iloc[trn][c].median()
            p[tst] = m.predict_proba(Xt)[:, 1]
        out.append(roc_auc_score(y, p))
    return out
del_shap = deletion_curve(lambda: list(imp.index))
del_rand = np.mean([deletion_curve(lambda s=s: list(np.random.default_rng(s).permutation(FEAT))) for s in range(5)], axis=0)
M["faithfulness"] = {"auc_after_removing_top5_shap": round(del_shap[5], 4), "auc_after_removing_random5": round(float(del_rand[5]), 4),
                     "curve_shap": np.round(del_shap, 4).tolist(), "curve_random": np.round(del_rand, 4).tolist()}
fig, ax = plt.subplots(figsize=(7, 3.8))
ax.plot(range(11), del_shap, color=BLUE, marker="o", markeredgecolor="#fcfcfb", markeredgewidth=2, label="Remove features in SHAP order")
ax.plot(range(11), del_rand, color=ORANGE, marker="o", markeredgecolor="#fcfcfb", markeredgewidth=2, label="Remove features at random (mean of 5)")
ax.axhline(0.5, color=MUTED, lw=0.8)
ax.set_xlabel("Number of features neutralised (set to training median)")
ax.set_ylabel("Out-of-fold ROC-AUC")
ax.legend()
finish(fig, FIG / "F12_faithfulness_deletion.png", "SHAP explanations are faithful to the model",
       "Accuracy collapses fastest when the features SHAP ranks highest are removed")

# ---------------------------------------------------------------- 8. GRS, calibration, external validity
A["GRS_prob"] = p_grs
A["GRS"] = (A.groupby("fy").GRS_prob.rank(pct=True) * 100).round(1)
A["GRS_band"] = pd.cut(A.GRS, [0, 50, 80, 95, 100.01], labels=["Low", "Moderate", "High", "Critical"], right=False)
band_rate = A.groupby("GRS_band").DECOUPLED.agg(["size", "mean"])
M["grs_bands"] = {str(k): {"n": int(v["size"]), "decoupled_rate": round(float(v["mean"]), 4)} for k, v in band_rate.iterrows()}
top_decile = A.GRS >= 90
M["lift_top_decile"] = round(float(A.loc[top_decile, "DECOUPLED"].mean() / A.DECOUPLED.mean()), 3)
M["triage_top20_recall"] = round(float(A.loc[A.GRS >= 80, "DECOUPLED"].sum() / A.DECOUPLED.sum()), 4)

bp = A.BROKEN_PROMISE.notna()
yb = A.loc[bp, "BROKEN_PROMISE"].values.astype(int)
ext = {"n": int(bp.sum()), "base_rate": round(float(yb.mean()), 4), "auc_grs": round(roc_auc_score(yb, A.loc[bp, "GRS_prob"]), 4)}
ci, _, _ = cluster_boot(A.loc[bp, "GRS_prob"].values, yb, A.loc[bp, "symbol"].values)
ext["auc_grs_ci"] = np.round(ci, 4).tolist()
q = pd.qcut(A.loc[bp, "GRS"], 5, labels=False)
ext["broken_rate_by_grs_quintile"] = A.loc[bp].groupby(q).BROKEN_PROMISE.mean().round(4).tolist()
import statsmodels.formula.api as smf  # noqa: E402
lb = smf.logit("BROKEN_PROMISE ~ I(GRS/10) + C(sector) + C(fy)", data=A[bp]).fit(disp=0)
ext["logit_or_per_10pts"] = round(float(np.exp(lb.params["I(GRS / 10)"])), 4)
ext["logit_p"] = float(lb.pvalues["I(GRS / 10)"])
# Mean reversion: the label rewards poor current level/trend, and noisy intensity changes reverse,
# so the raw forward association is biased downward. Control for current level and trend.
d2 = A[bp].dropna(subset=["z_int_s12", "z_dlog_int_s12"])
lb2 = smf.logit("BROKEN_PROMISE ~ I(GRS/10) + z_int_s12 + z_dlog_int_s12 + C(sector) + C(fy)", data=d2).fit(disp=0)
ext["controlled_logit"] = {"n": int(lb2.nobs), "or_per_10pts": round(float(np.exp(lb2.params["I(GRS / 10)"])), 4),
                           "p": float(lb2.pvalues["I(GRS / 10)"]),
                           "or_current_trend_z": round(float(np.exp(lb2.params["z_dlog_int_s12"])), 4),
                           "p_current_trend": float(lb2.pvalues["z_dlog_int_s12"])}
M["external_validity_broken_promise"] = ext

# Persistence: does GRS at t flag filings that are still decoupled at t+1 (beyond decoupling at t)?
nx = A[["symbol", "fy"]].assign(fy_next=A.fy.map({f: FY_ORDER[i + 1] for i, f in enumerate(FY_ORDER[:-1])}))
nx = nx.merge(A[["symbol", "fy", "DECOUPLED"]].rename(columns={"fy": "fy_next", "DECOUPLED": "DEC_next"}), on=["symbol", "fy_next"], how="left")
A["DEC_next"] = nx.DEC_next.values
pm = A.DEC_next.notna()
lp = smf.logit("DEC_next ~ I(GRS/10) + DECOUPLED + C(fy)", data=A[pm]).fit(disp=0)
M["persistence"] = {"n": int(pm.sum()), "auc_grs_for_next_year_decoupled": round(roc_auc_score(A.loc[pm, "DEC_next"], A.loc[pm, "GRS"]), 4),
                    "or_per_10pts_controlling_current_label": round(float(np.exp(lp.params["I(GRS / 10)"])), 4),
                    "p": float(lp.pvalues["I(GRS / 10)"])}

frac, mean_p = calibration_curve(y, p_grs, n_bins=10, strategy="quantile")
M["calibration"] = {"brier": round(brier_score_loss(y, p_grs), 4), "max_abs_gap": round(float(np.max(np.abs(frac - mean_p))), 4)}
fig, axs = plt.subplots(1, 2, figsize=(12, 3.9))
ax = axs[0]
ax.plot([0, 1], [0, 1], color=MUTED, lw=0.8)
ax.plot(mean_p, frac, color=BLUE, marker="o", markeredgecolor="#fcfcfb", markeredgewidth=2)
ax.set_xlabel("Predicted probability (out-of-fold)")
ax.set_ylabel("Observed decoupling rate")
ax.set_title("Calibration")
ax = axs[1]
qn = pd.qcut(A.loc[pm, "GRS"], 5, labels=False)
rates = A.loc[pm].groupby(qn).DEC_next.mean().values
M["persistence"]["next_year_decoupled_rate_by_grs_quintile"] = np.round(rates, 4).tolist()
ax.bar(range(1, 6), rates * 100, width=0.5, color=BLUE)
for i, v in enumerate(rates, 1):
    ax.text(i, v * 100 + 0.8, f"{v * 100:.0f}%", ha="center", fontsize=9, color=INK2)
ax.axhline(A.loc[pm, "DEC_next"].mean() * 100, color=MUTED, lw=0.8)
ax.set_xticks(range(1, 6), ["Q1\nlowest GRS", "Q2", "Q3", "Q4", "Q5\nhighest GRS"])
ax.set_ylabel("% decoupled in the following year")
ax.set_title("Persistence: next-year decoupling by GRS quintile")
ax.grid(axis="x", visible=False)
finish(fig, FIG / "F13_calibration_external.png", "The GRS is calibrated and flags gaps that persist into the next year",
       f"Right: n = {int(pm.sum()):,} firm-years with a following filing. Not supported: predicting next-year intensity rises "
       f"('broken promise', AUC = {ext['auc_grs']:.2f})")

# ---------------------------------------------------------------- 9. local explanations & counterfactuals
A_shap = S.copy()
A_shap.index = A.index
drivers = []
for i in A.index:
    s = A_shap.loc[i].sort_values(ascending=False)
    drivers.append("; ".join(f"{k} (+{v:.2f})" for k, v in s.head(3).items() if v > 0))
A["top_risk_drivers"] = drivers
A["top_mitigants"] = ["; ".join(f"{k} ({v:.2f})" for k, v in A_shap.loc[i].sort_values().head(2).items() if v < 0) for i in A.index]
thr = A.GRS_prob.quantile(0.8)
ACTION = {"vagueness_ratio": 0.25, "specificity_index": 0.75, "baseline_share": 0.75, "commit_unquantified": 0.25,
          "boilerplate_share": 0.25, "core_assured": None, "ghg_indep_assessed": None, "scope3_disclosed": None, "kpi_completeness": 0.75,
          "puffery_density": 0.25, "hedge_density": 0.25}
qs = {f: X[f].quantile(q) for f, q in ACTION.items() if q is not None}
cf_rows = []
for i in A.index[A.GRS_prob >= A.GRS_prob.quantile(0.95)]:
    x = X.loc[[i]].copy()
    p0 = final.predict_proba(x)[0, 1]
    steps = []
    for _ in range(4):
        best = None
        for f in ACTION:
            xx = x.copy()
            tgt = 1.0 if ACTION[f] is None else qs[f]
            if ACTION[f] is None and x[f].iloc[0] == 1:
                continue
            if ACTION[f] is not None and ((MONO.get(f, 0) > 0 and x[f].iloc[0] <= tgt) or (MONO.get(f, 0) < 0 and x[f].iloc[0] >= tgt)):
                continue
            xx[f] = tgt
            pn = final.predict_proba(xx)[0, 1]
            if best is None or pn < best[1]:
                best = (f, pn, xx)
        if best is None:
            break
        x = best[2]
        steps.append(best[0])
        if best[1] < thr:
            break
    p1 = final.predict_proba(x)[0, 1]
    cf_rows.append({"symbol": A.symbol[i], "fy": A.fy[i], "p_before": p0, "p_after": p1, "n_changes": len(steps),
                    "changes": " → ".join(steps), "below_triage_threshold": p1 < thr})
CF = pd.DataFrame(cf_rows)
CF.to_csv(TAB / "T20_counterfactuals_top5pct.csv", index=False)
M["counterfactuals"] = {"n_cases": int(len(CF)), "share_reaching_below_threshold": round(float(CF.below_triage_threshold.mean()), 4),
                        "median_changes": float(CF.n_changes.median()),
                        "most_common_first_change": CF.changes.str.split(" → ").str[0].value_counts().head(3).to_dict()}

cases = [A.GRS_prob.idxmax(), (A.GRS_prob - A.GRS_prob.median()).abs().idxmin(), A.GRS_prob.idxmin()]
fig, axs = plt.subplots(1, 3, figsize=(18, 4.6))
fig.subplots_adjust(wspace=0.85)  # room for each panel's long "feature = value" labels
for ax, i in zip(axs, cases):
    s = A_shap.loc[i]
    s = s.reindex(s.abs().sort_values(ascending=False).index[:8])[::-1]
    ax.barh([f"{k} = {X.loc[i, k]:.2f}" if pd.notna(X.loc[i, k]) else f"{k} = n/a" for k in s.index], s.values,
            color=[RED if v > 0 else BLUE for v in s.values], height=0.55)
    ax.axvline(0, color=MUTED, lw=0.8)
    ax.set_title(f"{A.company[i][:34]} ({A.fy[i][2:]})\nGRS {A.GRS[i]:.0f}/100 — {A.GRS_band[i]}", fontsize=9.5)
    ax.tick_params(axis="y", labelsize=7.5)
    ax.grid(axis="y", visible=False)
finish(fig, FIG / "F14_local_explanations.png", "Local explanations: why a specific filing scores high or low",
       "Top 8 SHAP contributions; red pushes risk up, blue pulls it down")
M["local_cases"] = [{"company": A.company[i], "fy": A.fy[i], "GRS": float(A.GRS[i]), "drivers": A.top_risk_drivers[i]} for i in cases]

# sector neutrality check
M["grs_by_sector_mean"] = A.groupby("sector").GRS.mean().round(1).to_dict()
M["grs_sector_kruskal_p"] = float(stats.kruskal(*[g.GRS for _, g in A.groupby("sector")]).pvalue)

keep = ["symbol", "company", "fy", "sector", "GRS", "GRS_prob", "GRS_band", "DECOUPLED", "GAP", "TALK_z", "WALK_z",
        "BROKEN_PROMISE", "top_risk_drivers", "top_mitigants"] + FEAT
A[keep].to_parquet(PROCESSED / "grs_scores.parquet")
A[keep].to_csv(ROOT / "outputs" / "grs_scores.csv", index=False)
S.assign(symbol=A.symbol, fy=A.fy).to_parquet(PROCESSED / "shap_values.parquet")
final.save_model(str(ROOT / "models" / "grs_xgb.json"))
json.dump(M, open(ROOT / "outputs" / "model_metrics.json", "w"), indent=2, default=float)
print(json.dumps({k: M[k] for k in ["permutation_test", "temporal_holdout", "ablation", "shap_fold_stability_spearman",
                                    "faithfulness", "external_validity_broken_promise", "counterfactuals", "grs_bands",
                                    "lift_top_decile", "top5_consensus"]}, indent=1, default=float))
