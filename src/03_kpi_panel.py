"""Stage 2a — Quantitative KPI panel, integrity checks and sector-relative performance.

Everything here is computed from the numbers companies themselves tagged in XBRL —
no model, no third-party rating.

Output: data/processed/kpi_panel.parquet (one row per filing)
"""
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(__file__))
from common import FY_ORDER, HIGH_IMPACT, INTERIM, PROCESSED, nic_to_sector  # noqa: E402

facts = pd.read_parquet(INTERIM / "facts.parquet")
facts = facts[facts.fy.isin(FY_ORDER)]
meta = pd.read_parquet(INTERIM / "filing_meta.parquet")
index = pd.read_csv(INTERIM / "filing_index.csv")
facts["num"] = pd.to_numeric(facts.value.str.replace(",", ""), errors="coerce")

KPI = {  # name: candidate XBRL elements (newest taxonomy first)
    "scope1": ["TotalScope1Emissions"],
    "scope2": ["TotalScope2Emissions"],
    "scope3": ["TotalScope3Emissions"],
    "energy": ["TotalEnergyConsumedFromRenewableAndNonRenewableSources", "TotalEnergyConsumption"],
    "energy_ren": ["TotalEnergyConsumedFromRenewableSources"],
    "water_wd": ["TotalVolumeOfWaterWithdrawal"],
    "water_cons": ["TotalVolumeOfWaterConsumption"],
    "waste_gen": ["TotalWasteGenerated"],
    "waste_rec": ["TotalWasteRecovered"],
    "turnover": ["Turnover"],
    "revenue": ["RevenueFromOperations"],
    "totrev": ["TotalRevenueOfTheCompany"],
    "paidup": ["ValueOfSharesPaidUp"],
    "int_s12_rep": ["TotalScope1AndScope2EmissionsIntensityPerRupeeOfTurnover", "TotalScope1AndScope2EmissionsPerRupeeOfTurnover"],
    "int_en_rep": ["EnergyIntensityPerRupeeOfTurnover"],
}
UNIT_SCALE = {"mtco2e": 1, "tco2e": 1, "ktco2e": 1e3, "tonne": 1, "kiloliters": 1, "inr": 1,
              "gigajoule": 1, "megajoule": 1e-3, "joule": 1e-9, "terajoule": 1e3, "kilojoule": 1e-6}


def scale_from_text(u: str) -> float:
    u = (u or "").lower()
    # "Million tonnes of CO2 equivalent" (e.g. TATASTEEL FY2022-23) previously fell through to 1.0
    if "million" in u or "mn " in u or "mmt" in u or "mtpa" in u:
        return 1e6
    if "crore" in u:
        return 1e7
    if "kg" in u or "kilogram" in u:
        return 1e-3
    if "kt" in u or "thousand" in u or "'000" in u:
        return 1e3
    if "lakh" in u:
        return 1e5
    return 1.0


# ---- long → wide, unit-normalised ------------------------------------------------
el2kpi = {e: k for k, es in KPI.items() for e in es}
k = facts[facts.element.isin(el2kpi)].copy()
k["kpi"] = k.element.map(el2kpi)
k["scale"] = k.unit.str.lower().map(UNIT_SCALE)
# FY2022-23 taxonomy stored units as separate free-text facts
unit_txt = facts[facts.element.str.startswith("UnitOfTotalScope")].assign(
    kpi=lambda d: d.element.map({"UnitOfTotalScope1Emissions": "scope1", "UnitOfTotalScope2Emissions": "scope2",
                                 "UnitOfTotalScope3Emissions": "scope3"}))
unit_txt = (unit_txt.dropna(subset=["kpi"]).drop_duplicates(["symbol", "fy", "period", "kpi"])
            .set_index(["symbol", "fy", "period", "kpi"]).value.to_dict())
pure = k.unit.eq("pure") | k.unit.isna()
k.loc[pure, "scale"] = [scale_from_text(unit_txt.get((s, f, p, kp))) if kp.startswith("scope") else np.nan
                        for s, f, p, kp in k.loc[pure, ["symbol", "fy", "period", "kpi"]].itertuples(index=False)]
k.loc[pure & k.kpi.isin(["water_wd", "water_cons", "waste_gen", "waste_rec", "turnover", "revenue", "totrev", "paidup"]), "scale"] = 1.0
k.loc[k.kpi.isin(["int_s12_rep", "int_en_rep"]), "scale"] = 1.0  # handled by scale-free comparison below
k["val"] = k.num * k.scale
k = k.sort_values("element").drop_duplicates(["symbol", "fy", "period", "kpi"])  # newest element name wins (alphabetic tie-break irrelevant: one per taxonomy)
W = k.pivot_table(index=["symbol", "fy"], columns=["kpi", "period"], values="val", aggfunc="first")
W.columns = [f"{a}_{b}" for a, b in W.columns]
W = W.reset_index()

# FY2022-23 energy has no unit: infer scale against the same year's value re-reported
# (with explicit units) as prior-year in the FY2023-24 filing.
raw_e = k[(k.kpi == "energy") & k.scale.isna() & (k.period == "CY")][["symbol", "fy", "num"]]
nxt = W[W.fy == "FY2023-24"][["symbol", "energy_PY"]].rename(columns={"energy_PY": "ref"})
raw_e = raw_e.merge(nxt, on="symbol", how="left")
CAND = np.array([1, 1e-3, 1e-6, 1e-9, 1e3, 3.6, 3.6e-3, 3.6e-6])  # GJ, MJ, kJ, J, TJ, MWh, kWh, Wh → GJ
def infer_scale(row):
    if not (row.num > 0) or not (row.ref > 0):
        return np.nan
    err = np.abs(np.log10(row.num * CAND / row.ref))
    return CAND[err.argmin()] if err.min() < 0.3 else np.nan  # accept only if within 2x
raw_e["e_scale"] = raw_e.apply(infer_scale, axis=1)
W = W.merge(raw_e[["symbol", "fy", "num", "e_scale"]], on=["symbol", "fy"], how="left")
W["energy_CY"] = W.energy_CY.fillna(W.num * W.e_scale)
# renewable energy in the same filing shares the total's (unstated) unit
ren_raw = k[(k.kpi == "energy_ren") & k.scale.isna() & (k.period == "CY")].set_index(["symbol", "fy"]).num
W["energy_ren_CY"] = W.energy_ren_CY.fillna(W.set_index(["symbol", "fy"]).index.map(ren_raw).to_series(index=W.index) * W.e_scale)
W = W.drop(columns=["num", "e_scale"])

# ---- turnover reconstruction -------------------------------------------------------
# ~10% of filings tag Turnover in ₹ lakh / million / crore while declaring the unit as INR. Every
# intensity is divided by turnover, so an unfixed scale error manufactures extreme "poor performance".
# Rule: reference = median of the same filing's other revenue fields (RevenueFromOperations,
# TotalRevenueOfTheCompany) that lie in a plausible range; else the firm's plausible values across
# years. Turnover is rescaled by the power of ten that brings it within ~2.2x of the reference;
# values that cannot be reconciled and are implausible are set to missing.
PLAUS = (1e8, 1.2e13)  # ₹10 crore … ₹12 lakh crore
SCALES = np.array([1, 1e3, 1e5, 1e6, 1e7, 1e-3, 1e-5, 1e-6, 1e-7])
def _plaus(v):
    return (v >= PLAUS[0]) & (v <= PLAUS[1])
cand = W[["symbol", "fy"] + [c for c in ("turnover_CY", "revenue_CY", "totrev_CY") if c in W]].melt(["symbol", "fy"], value_name="v").dropna()
cand = cand[_plaus(cand.v)]
ref_year = cand[cand.variable != "turnover_CY"].groupby(["symbol", "fy"]).v.median().to_dict()
ref_firm = cand.groupby("symbol").v.median().to_dict()
def _fix(sym, fy, v):
    if not (v > 0):
        return np.nan, "missing"
    ref = ref_year.get((sym, fy), ref_firm.get(sym, np.nan))
    if np.isfinite(ref):
        err = np.abs(np.log10(v * SCALES / ref))
        i = int(err.argmin())
        if err[i] < 0.35:
            return v * SCALES[i], "ok" if SCALES[i] == 1 else "rescaled"
    return (v, "unverified") if _plaus(v) else (np.nan, "implausible")
fixed = [_fix(s, f, v) for s, f, v in W[["symbol", "fy", "turnover_CY"]].itertuples(index=False)]
W["turnover_raw"] = W.turnover_CY
W["turnover_CY"] = [a for a, _ in fixed]
W["turnover_status"] = [b for _, b in fixed]
print("turnover reconstruction:", W.turnover_status.value_counts().to_dict())

# ---- filing-level qualitative flags ---------------------------------------------
cy = facts[facts.period == "CY"]
def flag(pattern, yes=("yes", "true", "yes assurance", "yes assessment")):
    s = cy[cy.element.str.contains(pattern, regex=True)]
    return s.groupby(["symbol", "fy"]).value.apply(lambda v: float(v.str.lower().str.strip().isin(yes).any()))

F = pd.DataFrame({
    "ghg_project_claimed": flag(r"^DoesTheEntityHaveAnyProjectRelatedToReducingGreenHouseGasEmission$"),
    "ghg_indep_assessed": flag(r"IndependentAssessmentOrEvaluationOrAssurance.*GreenHouseGas"),
    "energy_indep_assessed": flag(r"^AnyIndependentAssessmentOrEvaluationOrAssuranceHasBeenCarriedOutByAnExternalAgencyForEnergyConsumption$"),
    "water_indep_assessed": flag(r"IndependentAssessmentOrEvaluationOrAssurance.*ForWaterWithdrawal$"),
    "core_assured": flag(r"^WhetherTheCompanyHasUndertaken(?:Reasonable)?(?:AssessmentOr)?AssuranceOfTheBRSRCore$",
                         yes=("yes", "true", "yes assurance")),
    "core_assessed_or_assured": flag(r"^WhetherTheCompanyHasUndertaken(?:Reasonable)?(?:AssessmentOr)?AssuranceOfTheBRSRCore$"),
    "ghg_reasonable": flag(r"^AssuranceSubTypeForDetailsOfGreenHouseGasEmissionsAndItsIntensity$", yes=("reasonable",)),
    "zld_implemented": flag(r"^(?:TheEntityImplementedAMechanismForZeroLiquidDischarge|HasTheEntityImplementedAMechanismForZeroLiquidDischarge)$"),
    "env_noncompliance": flag(r"^IsTheEntityCompliantWithTheApplicableEnvironmentalLaw", yes=("no", "false")),
}).reset_index()
P = W.merge(F, on=["symbol", "fy"], how="left")

# ---- Benford's-law conformity of every numeric fact in the filing ---------------------
BEN = np.log10(1 + 1 / np.arange(1, 10))
def benford(v):
    v = v[(v >= 10) & np.isfinite(v)]
    if len(v) < 100:
        return np.nan, len(v)
    d = (v / 10 ** np.floor(np.log10(v))).astype(int).clip(1, 9)
    obs = np.bincount(d, minlength=10)[1:] / len(d)
    return np.abs(obs - BEN).mean(), len(v)  # Nigrini MAD
num = facts[facts.num.notna() & ~facts.unit.fillna("").str.contains("pure|Percent|Per", regex=True)]
b = num.groupby(["symbol", "fy"]).num.apply(lambda s: benford(s.values.astype(float)))
P = P.merge(pd.DataFrame(b.tolist(), index=b.index, columns=["benford_mad", "benford_n"]).reset_index(), on=["symbol", "fy"], how="left")

# ---- derived performance metrics -----------------------------------------------
pos = lambda s: s.where(s > 0)  # zeros are treated as not-disclosed for ratios

# ---- emissions / energy magnitude reconciliation ------------------------------------
# Some filers type emissions in million tonnes (or energy in TJ/PJ) under the taxonomy's tonne/GJ unit
# ("MtCO2e" is the taxonomy id for *metric* tonnes, and most filers use it correctly). Like the turnover
# fix above, a filing is rescaled only when two independent references agree:
#   (1) the physical ratio Scope 1+2 ÷ energy (tCO2e per GJ) is outside a plausible band and the
#       candidate power of ten brings it inside [0.003, 1];
#   (2) the rescaled intensity per ₹ of (already reconciled) turnover moves ≥100× closer to the
#       sector-year median.
# Whichever of emissions or energy gains more is rescaled — never both, never on (2) alone, so a genuine
# outlier is not pulled toward its peers. The factor applies to every period of the filing (one unit
# per filing) and is recorded in emissions_rescale / energy_rescale for audit.
_sector = pd.Series(P.set_index(["symbol", "fy"]).index.map(
    meta.drop_duplicates(["symbol", "fy"]).set_index(["symbol", "fy"]).nic_code), index=P.index).map(nic_to_sector)
_t = pos(P.turnover_CY) / 1e7
_is = pos(P.scope1_CY.fillna(0) + P.scope2_CY.fillna(0)) / _t
_ie = pos(P.energy_CY) / _t
_med_s = _is.groupby([P.fy, _sector]).transform("median")
_med_e = _ie.groupby([P.fy, _sector]).transform("median")
_BAND = (np.log10(0.003), np.log10(1.0))
_FACTORS = (1e-6, 1e-3, 1e3, 1e6)
def _reconcile(i_s, i_e, m_s, m_e):
    if not (i_s > 0 and i_e > 0 and m_s > 0 and m_e > 0):
        return 1.0, 1.0
    lr = np.log10(i_s / i_e)  # = log10(tCO2e per GJ); turnover cancels
    if _BAND[0] <= lr <= _BAND[1]:
        return 1.0, 1.0
    d_s, d_e = abs(np.log10(i_s / m_s)), abs(np.log10(i_e / m_e))
    best = None
    for f in _FACTORS:
        if _BAND[0] <= lr + np.log10(f) <= _BAND[1]:
            gain = d_s - abs(np.log10(i_s * f / m_s))
            if gain >= 2 and (best is None or gain > best[0]):
                best = (gain, f, 1.0)
        if _BAND[0] <= lr - np.log10(f) <= _BAND[1]:
            gain = d_e - abs(np.log10(i_e * f / m_e))
            if gain >= 2 and (best is None or gain > best[0]):
                best = (gain, 1.0, f)
    return (best[1], best[2]) if best else (1.0, 1.0)
_fac = [_reconcile(*v) for v in zip(_is, _ie, _med_s, _med_e)]
P["emissions_rescale"] = [a for a, _ in _fac]
P["energy_rescale"] = [b for _, b in _fac]
for c in [c for c in P.columns if c.startswith(("scope1_", "scope2_"))]:
    P[c] = P[c] * P.emissions_rescale
for c in [c for c in P.columns if c.startswith(("energy_CY", "energy_PY", "energy_PPY", "energy_L3", "energy_ren_"))]:
    P[c] = P[c] * P.energy_rescale
print("emission/energy reconciliation:", {"emissions_rescaled": int((P.emissions_rescale != 1).sum()),
                                          "energy_rescaled": int((P.energy_rescale != 1).sum())})
P["turnover_scale_error"] = P.turnover_status.isin(["rescaled", "implausible"]).astype(float)
P["s12"] = pos(P.scope1_CY.fillna(0) + P.scope2_CY.fillna(0))
P["turnover_cr"] = pos(P.turnover_CY) / 1e7
P["log_turnover"] = np.log10(P.turnover_cr)
P["int_s12"] = P.s12 / P.turnover_cr                                      # tCO2e per ₹ crore
P["int_energy"] = pos(P.energy_CY) / P.turnover_cr                        # GJ per ₹ crore
P["int_water"] = pos(P.water_cons_CY) / P.turnover_cr                     # kL per ₹ crore
P["renew_share"] = (P.energy_ren_CY / pos(P.energy_CY)).clip(0, 1)
P["waste_recovery"] = (P.waste_rec_CY / pos(P.waste_gen_CY)).clip(0, 1)
P["scope3_disclosed"] = (P.scope3_CY > 0).astype(float)
core = ["scope1_CY", "scope2_CY", "energy_CY", "water_wd_CY", "water_cons_CY", "waste_gen_CY"]
P["kpi_completeness"] = (P[core] > 0).mean(axis=1)

# Within-filing YoY (same filing, same units): absolute emissions change
P["dlog_s12_abs"] = np.log(P.s12) - np.log(pos(P.scope1_PY.fillna(0) + P.scope2_PY.fillna(0)))
# Reported intensity CY vs PY (scale-free because same filing & unit)
P["dlog_int_rep"] = np.log(pos(P.int_s12_rep_CY)) - np.log(pos(P.int_s12_rep_PY))

# Arithmetic consistency: reported intensity vs recomputed (s12 / turnover), any power-of-ten unit
ratio = np.log10(pos(P.int_s12_rep_CY) / (P.s12 / pos(P.turnover_CY)))
P["intensity_mismatch"] = (ratio - ratio.round()).abs()  # 0 = consistent up to a unit scaling
P["intensity_mismatch_flag"] = (P.intensity_mismatch > np.log10(1.25)).astype(float).where(ratio.notna())

# ---- restatement: prior-year value in filing t vs the value originally filed at t-1 ----
P = P.sort_values(["symbol", "fy"])
P["fy_idx"] = P.fy.map({f: i for i, f in enumerate(FY_ORDER)})
prev = P[["symbol", "fy_idx", "s12", "energy_CY", "water_cons_CY"]].copy()
prev["fy_idx"] += 1
P = P.merge(prev.rename(columns={"s12": "s12_orig_prev", "energy_CY": "energy_orig_prev", "water_cons_CY": "water_orig_prev"}),
            on=["symbol", "fy_idx"], how="left")
P["s12_PY"] = pos(P.scope1_PY.fillna(0) + P.scope2_PY.fillna(0))
def restate(new, old):
    return (np.abs(np.log(pos(new) / pos(old))))
P["restate_s12"] = restate(P.s12_PY, P.s12_orig_prev)
P["restate_energy"] = restate(P.energy_PY, P.energy_orig_prev)
P["restate_water"] = restate(P.water_cons_PY, P.water_orig_prev)
P["restatement_max"] = P[["restate_s12", "restate_energy", "restate_water"]].max(axis=1)
P["restated_flag"] = (P.restatement_max > np.log(1.10)).astype(float).where(P.restatement_max.notna())

# Panel YoY (original filings, sequential years) of recomputed intensity
P["int_s12_prev"] = P.groupby("symbol").int_s12.shift(1).where(P.groupby("symbol").fy_idx.diff() == 1)
P["dlog_int_s12"] = np.log(P.int_s12) - np.log(P.int_s12_prev)

# ---- sector, size, sector-relative deviation --------------------------------------
P = P.merge(meta[["symbol", "fy", "nic_code"]], on=["symbol", "fy"], how="left")
P["sector"] = P.nic_code.map(nic_to_sector)
P["high_impact"] = P.sector.isin(HIGH_IMPACT).astype(int)
P = P.merge(index[["symbol", "fy", "company", "n_submissions"]], on=["symbol", "fy"], how="left")
P["revised"] = (P.n_submissions > 1).astype(int)

def robust_z(s):
    med = s.median()
    mad = (s - med).abs().median() * 1.4826
    return (s - med) / mad if mad and np.isfinite(mad) and mad > 0 else s * np.nan

def rank_normal(s):  # for bounded shares with a mass at zero: rank-based inverse-normal scores
    from scipy.stats import norm
    r = s.rank(method="average")
    return pd.Series(norm.ppf((r - 0.5) / s.notna().sum()), index=s.index)

for col in ["int_s12", "int_energy", "int_water", "dlog_int_s12"]:
    x = np.log10(P[col]) if col.startswith("int_") else P[col]
    P[f"z_{col}"] = x.groupby([P.sector, P.fy]).transform(robust_z).clip(-5, 5)
for col in ["renew_share", "waste_recovery"]:
    P[f"z_{col}"] = P[col].groupby([P.sector, P.fy]).transform(rank_normal).clip(-5, 5)

P.to_parquet(PROCESSED / "kpi_panel.parquet")
print(P.shape)
print(P.groupby("fy")[["int_s12", "int_energy", "renew_share", "waste_recovery", "kpi_completeness",
                       "core_assured", "ghg_indep_assessed", "benford_mad", "intensity_mismatch_flag",
                       "restated_flag", "dlog_int_s12"]].agg(lambda s: round(s.median() if s.dtype.kind == 'f' and s.name.startswith(('int_', 'dlog', 'benford')) else s.mean(), 4)).T)
