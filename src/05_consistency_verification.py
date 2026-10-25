"""Stage 2b — Cross-year consistency, boilerplate, and numeric claim verification.

  * cross_year_sim     cosine similarity of a firm's environmental narrative (mean
                       sentence embedding) with its own previous-year narrative
  * boilerplate_share  share of a filing's environmental sentences that appear
                       verbatim in ≥5 OTHER companies' filings the same year
  * numeric claim verification — every sentence claiming a % reduction in
    emissions / energy / water is checked against the same filing's own XBRL
    numbers (CY vs PY). A claim is "contradicted" when the claimed direction
    (reduction) is opposite to what the tagged data show on BOTH the absolute and
    the intensity basis. Claims anchored to an older baseline year are excluded.

Output: data/processed/text_features.parquet, data/processed/claim_checks.parquet
"""
import os
import re
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(__file__))
from common import FY_ORDER, INTERIM, PROCESSED  # noqa: E402

S = pd.read_parquet(INTERIM / "sentences.parquet")
E = np.load(INTERIM / "sentence_embeddings.npy").astype(np.float32)
T = pd.read_parquet(PROCESSED / "text_features_basic.parquet")
K = pd.read_parquet(PROCESSED / "kpi_panel.parquet")

# ---- cross-year narrative similarity ---------------------------------------------
S["row"] = np.arange(len(S))
cent = {}
for key, idx in S.groupby(["symbol", "fy"]).row:
    v = E[idx.values].mean(0)
    cent[key] = v / (np.linalg.norm(v) + 1e-9)
sims = []
for (sym, fy), v in cent.items():
    i = FY_ORDER.index(fy)
    prev = cent.get((sym, FY_ORDER[i - 1])) if i > 0 else None
    sims.append((sym, fy, float(v @ prev) if prev is not None else np.nan))
X = pd.DataFrame(sims, columns=["symbol", "fy", "cross_year_sim"])

# sentence-level year-on-year carry-over: share of this year's sentences copied verbatim from last year
norm = S.sentence.str.lower().str.replace(r"[^a-z ]", "", regex=True).str.replace(r"\s+", " ", regex=True).str.strip()
S["norm"] = norm
prev_sets = {k: set(g) for k, g in S.groupby(["symbol", "fy"]).norm}
carry = []
for (sym, fy), g in S.groupby(["symbol", "fy"]).norm:
    i = FY_ORDER.index(fy)
    p = prev_sets.get((sym, FY_ORDER[i - 1])) if i > 0 else None
    carry.append((sym, fy, np.mean([s in p for s in g]) if p else np.nan))
X = X.merge(pd.DataFrame(carry, columns=["symbol", "fy", "verbatim_carryover"]), on=["symbol", "fy"])

# ---- cross-firm boilerplate --------------------------------------------------------
firms_per_sent = S.groupby(["fy", "norm"]).symbol.nunique().rename("n_firms")
S = S.join(firms_per_sent, on=["fy", "norm"])
X = X.merge(S.assign(bp=S.n_firms >= 6).groupby(["symbol", "fy"]).bp.mean().rename("boilerplate_share").reset_index(),
            on=["symbol", "fy"])

# ---- numeric reduction-claim verification ---------------------------------------
RED = re.compile(r"(?:reduc|decreas|lower|cut|sav|declin|drop)\w*\D{0,60}?(\d{1,2}(?:\.\d+)?)\s?(?:%|per ?cent)"
                 r"|(\d{1,2}(?:\.\d+)?)\s?(?:%|per ?cent)\s+(?:reduction|decrease|decline|lower|drop|saving)", re.I)
OLD_BASE = re.compile(r"\b(?:since|from|compared (?:to|with)|over|vs\.?|versus|relative to|baseline|base year)\b[^.]{0,25}\b(?:FY\s?)?(?:20[01]\d|202[0-3])\b"
                      r"|\bover the (?:last|past) (?:\w+ )?(?:years|decade)\b|\bsince inception\b|\bcumulative(?:ly)?\b|\bby 20[2-7]\d\b|\btarget", re.I)
TOPIC = [("emissions", re.compile(r"emission|ghg|carbon|co2|scope [12]", re.I)),
         ("energy", re.compile(r"energy|electricity|power consumption|fuel", re.I)),
         ("water", re.compile(r"water", re.I))]
c = S[S.claim_yes >= 0.5].copy()
m = c.sentence.str.extract(RED)
c["claimed_pct"] = pd.to_numeric(m[0].fillna(m[1]), errors="coerce")
c = c[c.claimed_pct.between(0.1, 99)]
c["topic_num"] = c.sentence.apply(lambda s: next((t for t, r in TOPIC if r.search(s)), None))
c = c.dropna(subset=["topic_num"])
c["old_baseline"] = c.sentence.str.contains(OLD_BASE)
c = c.merge(K[["symbol", "fy", "s12", "s12_PY", "dlog_int_rep", "energy_CY", "energy_PY", "int_en_rep_CY", "int_en_rep_PY",
               "water_cons_CY", "water_cons_PY", "turnover_CY"]], on=["symbol", "fy"], how="left")
d_abs = np.select([c.topic_num.eq("emissions"), c.topic_num.eq("energy"), c.topic_num.eq("water")],
                  [np.log(c.s12 / c.s12_PY), np.log(c.energy_CY / c.energy_PY), np.log(c.water_cons_CY / c.water_cons_PY)], np.nan)
c["actual_dlog_abs"] = d_abs
# intensity basis (same filing, same unit): reported GHG intensity and reported energy intensity per ₹ turnover
c["actual_dlog_int"] = np.select([c.topic_num.eq("emissions"), c.topic_num.eq("energy")],
                                 [c.dlog_int_rep, np.log(c.int_en_rep_CY.where(c.int_en_rep_CY > 0) / c.int_en_rep_PY.where(c.int_en_rep_PY > 0))], np.nan)
# a claim is checkable only if BOTH the absolute and the intensity change are observable and no multi-year / target framing
checkable = ~c.old_baseline & np.isfinite(c.actual_dlog_abs) & np.isfinite(c.actual_dlog_int)
up_abs = c.actual_dlog_abs > np.log(1.02)
up_int = c.actual_dlog_int > np.log(1.02)
c["status"] = np.where(~checkable, "not checkable", np.where(up_abs & up_int, "contradicted", "consistent"))
c.drop(columns=["norm", "row"], errors="ignore").to_parquet(PROCESSED / "claim_checks.parquet")
print("numeric reduction claims:", len(c), c.status.value_counts().to_dict(), c.topic_num.value_counts().to_dict())

v = c[c.status != "not checkable"].groupby(["symbol", "fy"]).agg(
    n_checkable_claims=("status", "size"), claim_contradiction_rate=("status", lambda s: (s == "contradicted").mean())).reset_index()
X = X.merge(v, on=["symbol", "fy"], how="left")
X["n_checkable_claims"] = X.n_checkable_claims.fillna(0)

out = T.merge(X, on=["symbol", "fy"], how="left")
out.to_parquet(PROCESSED / "text_features.parquet")
print(out[["cross_year_sim", "verbatim_carryover", "boilerplate_share", "claim_contradiction_rate"]].describe().T)
