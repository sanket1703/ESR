"""Stage 3d — Construct-validity and robustness checks for the GRS.

Q1  What do the risk features actually predict?  Decompose the label:
      TALK_HIGH (top-20% TALK), WALK_LOW (bottom-20% WALK), DECOUPLED, DECOUPLED_SA.
    If the features only predicted TALK_HIGH, the GRS would be a "talkative filer" detector.
Q2  Does the result survive a size-adjusted performance benchmark (DECOUPLED_SA)?
Q3  Does it survive dropping the size control entirely (text + integrity + assurance only)?
Q4  Forward validity of each variant against next-year BROKEN_PROMISE.
Q5  Label-threshold sensitivity (top 10% / 20% / 30% gap).
"""
import json
import os
import sys
import warnings

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, roc_auc_score
from sklearn.model_selection import StratifiedGroupKFold
from xgboost import XGBClassifier

sys.path.insert(0, os.path.dirname(__file__))
from common import PROCESSED, ROOT, TAB  # noqa: E402

warnings.filterwarnings("ignore")
A = pd.read_parquet(PROCESSED / "analysis_dataset.parquet").reset_index(drop=True)
FEAT = [f for f in pd.read_csv(PROCESSED / "feature_dictionary.csv", index_col=0).index if A[f].nunique() > 1]
NO_SIZE = [f for f in FEAT if f != "log_turnover"]
TEXT_ONLY = ["vagueness_ratio", "specificity_index", "cb_specificity", "hedge_density", "puffery_density", "aspiration_density",
             "commit_unquantified", "baseline_share", "cross_year_sim", "verbatim_carryover", "boilerplate_share"]
MONO = {"vagueness_ratio": 1, "specificity_index": -1, "cb_specificity": -1, "hedge_density": 1, "puffery_density": 1,
        "aspiration_density": 1, "commit_unquantified": 1, "baseline_share": -1, "boilerplate_share": 1,
        "intensity_mismatch": 1, "restatement_max": 1, "claim_contradiction_rate": 1, "core_assured": -1,
        "ghg_indep_assessed": -1, "kpi_completeness": -1}


def top(s, q):
    return (s >= s.groupby(A.fy).transform(lambda x: x.quantile(q))).astype(int)


A["TALK_HIGH"] = top(A.TALK_z, 0.8)
A["WALK_LOW"] = top(-A.WALK_z, 0.8)
for q, name in [(0.9, "DECOUPLED_10"), (0.7, "DECOUPLED_30")]:
    A[name] = top(A.GAP, q)


def oof(y, cols, mono=False):  # same specification as the GRS model (08_model_xai.GRS_MONO)
    X = A[cols].astype(float)
    p = np.zeros(len(A))
    for tr, te in StratifiedGroupKFold(5, shuffle=True, random_state=42).split(X, y, A.symbol):
        m = XGBClassifier(n_estimators=400, max_depth=3, learning_rate=0.03, subsample=0.8, colsample_bytree=0.8,
                          min_child_weight=5, reg_lambda=2.0, n_jobs=4, random_state=42,
                          monotone_constraints=tuple(MONO.get(c, 0) for c in cols) if mono else None)
        m.fit(X.iloc[tr], y[tr])
        p[te] = m.predict_proba(X.iloc[te])[:, 1]
    return p


bp = A.BROKEN_PROMISE.notna().values
yb = A.loc[bp, "BROKEN_PROMISE"].astype(int).values
rows = []
for label in ["TALK_HIGH", "WALK_LOW", "DECOUPLED", "DECOUPLED_SA", "DECOUPLED_10", "DECOUPLED_30"]:
    y = A[label].values
    for fs_name, cols in [("all features", FEAT), ("no size control", NO_SIZE), ("text only", TEXT_ONLY)]:
        p = oof(y, cols)
        rows.append({"label": label, "feature_set": fs_name, "auc": roc_auc_score(y, p), "pr_auc": average_precision_score(y, p),
                     "base_rate": y.mean(), "auc_next_year_broken_promise": roc_auc_score(yb, p[bp])})
        print(rows[-1], flush=True)
R = pd.DataFrame(rows).round(4)
R.to_csv(TAB / "T21_robustness_label_featureset.csv", index=False)

# univariate directions under the size-adjusted label
from scipy import stats  # noqa: E402
uni = {}
for f in FEAT:
    a = A.loc[A.DECOUPLED_SA == 1, f].dropna()
    b = A.loc[A.DECOUPLED_SA == 0, f].dropna()
    u = stats.mannwhitneyu(a, b)
    uni[f] = {"cliffs_delta": round(2 * u.statistic / (len(a) * len(b)) - 1, 4), "p": float(u.pvalue)}
out = {"auc_table": R.to_dict(orient="records"), "univariate_size_adjusted": uni,
       "overlap_DECOUPLED_vs_SA_jaccard": round(float(((A.DECOUPLED == 1) & (A.DECOUPLED_SA == 1)).sum() / ((A.DECOUPLED == 1) | (A.DECOUPLED_SA == 1)).sum()), 4),
       "corr_size_WALK_SA": round(float(A[["log_turnover", "WALK_SA"]].corr("spearman").iloc[0, 1]), 4)}
json.dump(out, open(ROOT / "outputs" / "robustness.json", "w"), indent=2)
print(R.to_string())
print({k: v for k, v in out.items() if k != "auc_table" and k != "univariate_size_adjusted"})
print(pd.DataFrame(uni).T.sort_values("cliffs_delta").to_string())
