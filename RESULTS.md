# Explainable Greenwashing Risk Score (GRS) for India's BRSR — Results

*Research-in-progress. Every number below is computed from public data by the scripts in `src/`; the
source table/figure is cited next to each claim. Figures: `outputs/figures/`, tables: `outputs/tables/`,
machine-readable numbers: `outputs/key_numbers.json`, `outputs/model_metrics.json`, `outputs/robustness.json`.*

---

## 0. Headline numbers (slide 1)

| # | Finding | Number | Source |
|---|---|---|---|
| 1 | BRSR filings analysed (NSE XBRL, FY2022-23 → FY2025-26) | **4,713 filings · 1,382 companies · 19 sectors** | T1 |
| 2 | Environmental sentences classified by ClimateBERT | **163,961** (43,816 environmental claims) | §2 |
| 3 | Green *talk* vs green *walk* (sector-relative) | **Spearman ρ = 0.036** — essentially unrelated | F08 |
| 4 | Filings with turnover XBRL-tagged in the wrong unit (₹ lakh/crore as ₹) | **≈10% every year** (474 filings) | §3 |
| 5 | Environmental narrative, balanced panel of 935 firms | **+59% words** (512 → 813), 77% of firms wrote more | T3 |
| 6 | Vagueness of environmental claims over the same period | **no significant change** (0.41 → 0.43, p = 0.15) | T3 |
| 7 | Commitments with no number and no target year | **84.6%** of 67,226 commitment sentences | key_numbers: claim_level |
| 8 | Numeric "% reduction" claims contradicted by the company's own XBRL data | **22%** of checkable claims (48 / 218; 42 firms) | T13 |
| 9 | Median Scope 1+2 intensity, balanced panel | **12.3 → 9.4 tCO2e/₹ cr (−24%)**, but energy intensity **+14%** | T4 |
| 10 | BRSR Core assessed or assured | **0% → 44%** of filers (FY22-23 → FY25-26) | F02 |
| 11 | GRS model (XGBoost + SHAP, firm-grouped 5-fold CV) | **AUC 0.695** [0.672–0.719]; out-of-time FY25-26 **0.693**; permutation p = 0.01 | T15 |
| 12 | Explanations | SHAP ↔ glass-box EBM rank agreement **τ = 0.81**; fold stability **ρ = 0.94** | T19 |
| 13 | Triage value | "Critical" band: **48%** decoupled vs **11%** in "Low"; top decile lift **2.2×** | model_metrics |

---

## 1. Data

### 1.1 Sources

| Source | Content | Access |
|---|---|---|
| NSE corporate filings API (`/api/corporate-bussiness-sustainabilitiy`) | Index + XBRL instance of every BRSR filed with NSE | Public, no login |
| SEBI BRSR XBRL taxonomy (2023 → 2026-02-28) | ~600 tagged data points per filing (numeric + narrative) | In each instance |
| ClimateBERT models (Webersinke et al.; Bingler et al.; Stammbach et al.) | Sentence classifiers: environmental claim, commitment, specificity, sentiment | HuggingFace |
| ClimateBERT expert-labelled test sets | Held-out validation of the four classifiers | HuggingFace |

No proprietary ESG rating is used anywhere: performance ("walk") comes from the companies' own tagged KPIs.

### 1.2 Coverage (T1)

| | FY22-23 | FY23-24 | FY24-25 | FY25-26 | Total |
|---|---|---|---|---|---|
| BRSR filings | 1,076 | 1,178 | 1,227 | 1,232 | **4,713** |

- Unique companies: **1,382**; balanced panel (all four years): **942** firms.
- XBRL facts parsed: **1.81 million**; narrative text blocks: **222,557**.
- Analysis sample for the GRS (≥3 environmental claims and ≥3 performance KPIs): **3,771 filings, 1,211 firms**.

### 1.3 NLP extractor validation (held-out expert labels)

| Classifier (ClimateBERT) | Test n | Accuracy | F1 |
|---|---|---|---|
| Environmental claim | 265 | 0.876 | 0.703 (P = 0.89, R = 0.58) |
| Commitment | 320 | 0.803 | 0.727 |
| Specificity | 320 | 0.781 | 0.667 |
| Sentiment (risk / neutral / opportunity) | 320 | 0.797 | 0.784 (macro) |

The claim detector is high-precision / moderate-recall at the default threshold: claim *counts* are
conservative lower bounds, while *ratios among detected claims* (vagueness, specificity) rest on the high
precision. An environmental claim = claim detector positive **and** an environmental keyword (the detector
alone also fires on generic social "positive impact" statements).

---

## 2. Data-quality findings (a result in their own right)

| Check | Result | Source |
|---|---|---|
| **Turnover unit-scale errors** — Turnover tagged in ₹ lakh / million / crore while declared as ₹, detected by reconciling with RevenueFromOperations / TotalRevenue and the firm's other years | **474 of 4,689 filings (≈10%/yr)**: 418 rescaled, 56 unrecoverable | `kpi_panel.parquet: turnover_status` |
| Reported emission intensity ≠ recomputed (Scope 1+2 ÷ turnover), off by >25% after allowing any power-of-ten unit | **23.6%** (FY22-23) → **6.7–7.7%** (FY23-24 onward) | T4 |
| Prior-year Scope 1+2 restated by >10% in the next filing | **25.3%** (FY23-24) → **14.0%** → **10.3%** (FY25-26) | T4 |
| Prior-year energy restated by >10% | 18.9% → 22.4% → 17.3% | T4 |
| Benford's law, 24,267 environmental KPI values | **Close conformity** (MAD 0.0016; χ² p = 0.21) | F07 |
| Benford by year | FY22-23 marginal (MAD 0.0051, p = 0.021); FY23-24 → FY25-26 conform (p ≥ 0.80) | key_numbers |
| Benford by assurance | Assured: p = 0.34 · Not assured: p = 0.046 | key_numbers |

**Why it matters:** before fixing turnover, 10% of filings had emission intensities inflated by 10⁵–10⁷, which
(i) overstated national median intensity by ~50% (18.1 vs 12.2 tCO2e/₹ cr) and (ii) manufactured a spurious
"small firms greenwash" effect in the first model run (AUC 0.78, dominated by turnover). XBRL tagging
quality is a precondition for any automated ESG screening — a direct input to SEBI's assurance agenda.

---

## 3. How the disclosure itself is changing (F01, T2, T3)

Balanced panel, FY22-23 vs FY25-26 (paired Wilcoxon):

| Metric (median per filing) | FY22-23 | FY25-26 | Firms increasing | p |
|---|---|---|---|---|
| Environmental words | 512 | 813 | 77.3% | 1.6e-77 |
| Environmental claims | 6 | 10 | 69.5% | 1.5e-68 |
| Claim share of environmental sentences | 0.24 | 0.27 | 57.1% | 3.3e-12 |
| Specificity index (claims with number+unit or dated number) | 0.00 | 0.09 | 41.1% | 1.5e-05 |
| **Vagueness ratio** (hedged/aspirational/puffed and unquantified) | 0.41 | 0.43 | 47.1% | **0.15 (n.s.)** |
| Commitments without number or target year | 0.91 | 0.88 | 30.5% | 1.2e-10 |
| Hedging words per 100 claim words | 0.22 | 0.24 | 31.1% | 3.0e-06 |

Claim level, all 43,816 environmental claims pooled (`key_numbers.json: claim_level`):

| | FY22-23 | FY23-24 | FY24-25 | FY25-26 | All |
|---|---|---|---|---|---|
| Environmental claims | 7,830 | 9,940 | 12,372 | 13,674 | 43,816 |
| Specific (number+unit, or number with date/baseline) | 12.8% | 13.2% | 13.7% | 13.6% | **13.4%** |
| Vague (hedged/aspirational/puffed, no quantity) | 42.2% | 42.7% | 41.7% | 43.4% | **42.5%** |
| State a baseline | | | | | **0.9%** |

Commitment sentences (67,226): **84.6%** carry neither a number nor a target year.

Claim volume rose 75% (7,830 → 13,674) while the specific share moved only 0.8 points.

> **Slide message:** disclosure volume grew ~60% in three years; vagueness did not fall. More talk, not better talk.

---

## 4. Environmental performance (the "walk") (F02, T4)

Balanced panel medians (unit-corrected):

| KPI | FY22-23 | FY23-24 | FY24-25 | FY25-26 | Change |
|---|---|---|---|---|---|
| Scope 1+2 intensity (tCO2e / ₹ crore) | 12.33 | 11.88 | 11.17 | 9.43 | **−24%** |
| Energy intensity (GJ / ₹ crore) | 65.9 | 66.0 | 71.1 | 74.9 | **+14%** |
| Water intensity (kL / ₹ crore) | 96.3 | 83.4 | 76.1 | 66.6 | −31% |
| Renewable share of energy | 0.6% | 4.2% | 6.0% | 7.1% | |
| Waste recovery rate | 37.7% | 47.3% | 63.2% | 68.7% | |
| Firms whose intensity fell vs previous year | – | 53.8% | 59.6% | 65.8% | |
| Scope 3 disclosed | 17.6% | 26.7% | 34.7% | 41.7% | |

- Median annual change in Scope 1+2 intensity: **−4.85%** (Wilcoxon p = 4e-17, n = 2,337 firm-years).
- Emission intensity falls while energy intensity rises → decarbonisation is coming from a cleaner energy
  mix, not from using less energy.
- Sector medians (T5): cement 188, oil/gas/mining 50, metals 49, chemicals 42 … financial services 1.1 tCO2e/₹ cr.

---

## 5. Assurance (F02, T12)

| | FY22-23 | FY23-24 | FY24-25 | FY25-26 |
|---|---|---|---|---|
| BRSR Core assessed or assured | 0% | 18.6% | 27.4% | 44.5% |
| GHG data independently assessed | 21.3% | 33.3% | 39.5% | 53.2% |
| …of which *reasonable* (vs limited) assurance | – | 88.5% | 84.7% | 85.3% |

**Within-firm effect of starting BRSR Core assurance** (two-way FE, 313–320 switching firms): no significant
change in specificity (β = −0.006, p = 0.51), vagueness (β = +0.019, p = 0.18), restatements (p = 0.41) or
intensity mismatch (p = 0.72); marginal gains in KPI completeness (+2.0 pp, p = 0.077) and Scope 3 disclosure
(+4.7 pp, p = 0.074). **Assurance, as currently scoped, verifies numbers but does not change how firms write.**

---

## 6. Decoupling: does green talk track green performance? (F08)

- **TALK** (sector-year z): claim share, commitment share, opportunity framing, claim volume, GHG-project claim.
- **WALK** (sector-year z): −emission / −energy / −water intensity, renewable share, waste recovery, −YoY intensity trend.
- **GAP = TALK − WALK**; **DECOUPLED** = top 20% of GAP within each fiscal year (Delmas & Burbano, 2011).

| | Value |
|---|---|
| Spearman ρ(TALK, WALK), n = 3,771 | **0.036** (p = 0.025) |
| Most negative sectors (greener talk ↔ worse performance) | Textiles −0.24, Oil/Gas/Mining −0.17, Trade −0.09 |
| Most aligned sectors | Transport 0.27, IT/Telecom/Media 0.25, Autos 0.21 |

> **Slide message:** in India's mandatory regime, how green a company sounds tells you almost nothing about
> how green its numbers are — the empirical premise for a screening tool.

---

## 7. What distinguishes decoupled filings (F04, F06, T6, T9–T11)

### 7.1 Univariate (Mann–Whitney, Cliff's δ, BH-FDR; decoupled vs other)

| Higher in decoupled filings | δ | q | | Lower in decoupled filings | δ | q |
|---|---|---|---|---|---|---|
| Puffery density | +0.101 | <0.001 | | Verbatim carry-over from last year | −0.112 | <0.001 |
| Aspiration density | +0.093 | <0.001 | | Intensity mismatch | −0.096 | <0.001 |
| Vagueness ratio | +0.088 | <0.001 | | Unquantified commitments | −0.070 | 0.005 |
| KPI completeness | +0.073 | <0.001 | | Cross-firm boilerplate | −0.045 | <0.001 |
| ClimateBERT specificity | +0.076 | 0.003 | | | | |
| Hedge density | +0.069 | 0.005 | | | | |

Effect sizes are **small** (|δ| ≤ 0.11): language alone is a weak discriminator — consistent with the GRS
being a triage signal, not a detector.

### 7.2 Multivariate (standardised coefficients on GAP; sector + year FE; firm-clustered SE)

| Feature | Pooled OLS β (p) | Firm+year FE β (p) |
|---|---|---|
| Puffery density | +0.118 (<0.001) | +0.069 (0.050) |
| Aspiration density | +0.057 (0.15) | +0.092 (0.026) |
| ClimateBERT specificity | +0.119 (0.002) | +0.103 (0.014) |
| Lexical specificity index | **−0.112 (0.012)** | +0.022 (0.64) |
| Unquantified commitments | −0.157 (<0.001) | −0.021 (0.65) |
| Cross-firm boilerplate | −0.096 (0.003) | −0.036 (0.18) |
| KPI completeness | +0.252 (<0.001) | +0.095 (0.031) |
| GHG independently assessed | +0.086 (0.031) | −0.057 (0.15) |
| log turnover | −0.105 (0.009) | −1.109 (<0.001) |
| Fit | adj. R² = 0.069, n = 3,771 | within R² = 0.103, 1,211 firms |

Logit on DECOUPLED: pseudo-R² = 0.026. Max VIF = 2.88 (no multicollinearity problem).

**Reading the signs honestly**
- *Supports H1 (vagueness):* puffery and aspirational language are associated with a larger gap, also within firm.
- *Mixed on H2 (specificity):* the lexical specificity index lowers the gap cross-sectionally, but ClimateBERT's
  specificity raises it — the model-based measure also rewards specific-sounding *plans*, not only verifiable numbers.
- *Measurability bias:* higher KPI completeness → larger gap, because firms that report more KPIs are measured
  on more of them. This is a limitation of any disclosure-based "walk" and is discussed in §11.

---

## 8. Claim-level verification against the company's own numbers (T13, T14)

Every environmental claim stating a % reduction in emissions, energy or water was checked against the same
filing's XBRL (current vs prior year). "Contradicted" = the tagged data rose by >2% on **both** the absolute and
the per-₹-turnover basis; claims framed over multi-year baselines, targets or cumulative periods are excluded.

| Topic | Consistent | Contradicted | Not checkable |
|---|---|---|---|
| Emissions | 136 | 30 | 157 |
| Energy | 34 | 18 | 31 |
| Water | 0 | 0 | 69 (no intensity basis) |
| **Total** | **170** | **48 (22%)** | 257 |

48 contradicted claims across **42 companies** — concrete, auditable leads (examples in T14).

---

## 9. The GRS model and explainability (F09–F14, T15–T20, `model_metrics.json`)

**Target:** DECOUPLED (top-20% talk–walk gap within year). **Features:** 22 risk features in five pillars;
none is an input to TALK or WALK. **Validation:** 5-fold CV grouped by company (no firm in both train and test).

### 9.1 Model comparison (T15)

| Model | ROC-AUC [95% firm-cluster bootstrap] | PR-AUC (base 0.20) | Brier |
|---|---|---|---|
| **XGBoost — GRS** | **0.695** [0.672–0.719] | 0.361 | 0.148 |
| Explainable Boosting Machine (glass-box GAM) | 0.683 [0.661–0.705] | 0.336 | 0.150 |
| XGBoost with theory-imposed monotone directions | 0.622 [0.598–0.644] | 0.276 | 0.158 |
| Logistic regression | 0.610 [0.585–0.634] | 0.257 | 0.158 |
| Baseline: size + verbosity only | 0.597 [0.567–0.624] | 0.261 | 0.158 |

- GRS − logit ΔAUC: **+0.053 to +0.118** (95% CI) → non-linear effects and interactions matter
  (interactions carry **44%** of total SHAP attribution).
- **Label-permutation test:** null AUC 0.496 (95th pct 0.520) vs observed 0.695 → **p = 0.0099** (100 permutations).
- **Out-of-time:** train FY22-23…FY24-25 → test FY25-26: **AUC 0.693** (n = 1,054).
- **Why not the monotone model?** Imposing the hypothesised directions costs 0.07 AUC because the data contradict
  several priors (e.g. specific-sounding claims are *more* common in decoupled filings). It is kept as a
  sensitivity result; the explanation layer (SHAP) makes the learned directions visible instead of assumed.

### 9.2 Which pillar carries the signal? (T16, ablation)

| Pillar | AUC without it | Δ | AUC with it alone |
|---|---|---|---|
| **Linguistic quality** (8 features) | 0.628 | **−0.067** | **0.663** |
| Data integrity (7) | 0.679 | −0.016 | 0.605 |
| Controls (size, high-impact) | 0.685 | −0.010 | 0.514 |
| Assurance (2) | 0.693 | −0.002 | 0.511 |
| Consistency (3) | 0.694 | −0.001 | 0.544 |

### 9.3 Global explanation (F09, F10)

Top mean |SHAP|: intensity mismatch 0.31 · ClimateBERT specificity 0.24 · hedge density 0.21 · puffery 0.18 ·
size 0.17 · lexical specificity 0.17 · aspiration 0.15 · vagueness 0.13 · verbatim carry-over 0.11.
Top interactions: intensity mismatch × size, intensity mismatch × high-impact sector, hedging × intensity mismatch.

### 9.4 Is the explanation trustworthy? (xAI audit)

| Test | Result | Interpretation |
|---|---|---|
| Cross-method agreement, Kendall τ of importance ranks (T19) | SHAP–EBM **0.81** · SHAP–permutation **0.69** · EBM–permutation 0.71 · any–logit ≤ 0.24 | Non-linear methods agree; linear coefficients do not capture the model |
| Stability across CV folds (Spearman of mean \|SHAP\|) | mean **0.94**, min 0.92 | Explanations do not depend on the training sample |
| Faithfulness (deletion test, F12) | Neutralising top-5 SHAP features → AUC **0.601**; 5 random → **0.679** | SHAP ranks what the model actually uses |
| Calibration (F13) | Brier 0.148; max bin gap **0.05** | Scores can be read as probabilities |
| Actionable counterfactuals (T20, top-5% cases) | **85%** fall below the triage threshold after a median **2** changes; first change usually puffery (85), hedging (58), specificity (35) | Explanations point to concrete disclosure fixes |
| Sector neutrality | Mean GRS by sector 43–55 (Kruskal p < 0.001) | Modest residual sector differences; within-sector ranking recommended |

### 9.5 Triage value (GRS bands, within-year percentiles)

| Band | GRS | Filings | Decoupled rate |
|---|---|---|---|
| Low | 0–50 | 1,882 | 11.3% |
| Moderate | 50–80 | 1,130 | 23.1% |
| High | 80–95 | 567 | 33.7% |
| **Critical** | 95–100 | 192 | **47.9%** |

Top-decile lift **2.17×**; reviewing the top 20% of filings captures **37%** of decoupled filings.

### 9.6 Forward validity — reported honestly

| Test | Result |
|---|---|
| **Persistence:** does GRS(t) predict DECOUPLED(t+1) beyond DECOUPLED(t)? | **Yes** — OR **1.08 per 10 GRS points** (p = 3.5e-5); AUC 0.626, n = 2,513. Next-year decoupling by GRS quintile: **9.7% → 18.5% → 21.9% → 27.6% → 30.0%** (F13) |
| "Broken promise": GHG claimers whose sector-adjusted intensity rises at t+1 | **No** — AUC 0.50; controlled for current level and trend OR 1.007 (p = 0.73) |

The GRS flags filings whose talk–walk gap *persists*, but it does not forecast next-year emissions
trajectories. Next-year intensity change is dominated by mean reversion (current trend OR 0.88, p < 0.001).
This bounds what the GRS can claim: a disclosure-quality triage signal, not an emissions forecast.

---

## 10. Robustness and construct validity (T21, `robustness.json`)

### 10.1 What do the features actually predict?

| Target | All features | No size control | Text only |
|---|---|---|---|
| TALK_HIGH (top-20% green narrative) | 0.728 | 0.735 | 0.734 |
| WALK_LOW (bottom-20% performance) | 0.668 | 0.655 | **0.532** |
| **DECOUPLED** (GRS label) | **0.695** | 0.691 | 0.664 |
| DECOUPLED_SA (performance vs same-size peers) | 0.681 | 0.683 | 0.675 |
| DECOUPLED, top 10% | 0.717 | 0.711 | 0.674 |
| DECOUPLED, top 30% | 0.701 | 0.694 | 0.664 |

- Text alone predicts how green a filing *sounds* (0.73) but not how green its numbers are (0.53): the model
  links the two through **data-integrity** features (e.g. intensity mismatch), not through language alone.
- Results are stable to a size-adjusted benchmark (Jaccard overlap of flagged sets **0.85**; ρ(size, WALK_SA) = −0.007),
  to dropping the size control, and to the 10% / 30% label thresholds.
- Under the size-adjusted label the same directions hold: puffery δ = +0.12, ClimateBERT specificity +0.10,
  vagueness +0.07; verbatim carry-over −0.12, intensity mismatch −0.10 (T21 / robustness.json).

### 10.2 Corrections made during the analysis (documented for transparency)

| Issue found | Effect before fix | Fix |
|---|---|---|
| Turnover unit-scale errors (10% of filings) | Spurious size effect; first-run AUC 0.78 driven by turnover | Reconciled against revenue fields; flagged as a feature |
| Quantity regex missed "%"-terminated numbers | Specificity understated (7.8% vs 13.4%) | Regex fixed + unit-tested |
| Linear size adjustment over-corrected | ρ(size, GAP_SA) flipped to +0.19 | Size-decile peer demeaning |
| Sentiment validation compared mis-ordered labels | Reported 37% accuracy | Label map aligned → 79.7% |
| Numeric claim checks on absolute values only | 33% "contradicted" (inflated) | Require absolute **and** intensity rise → 22% |
| Grounding guard's numeric tolerance was too loose (0.051 absolute) | A wrong "0.15" passed for a true 0.141 in a negative-control test | Tightened to 0.006 / 0.3%; re-verified against 6 tamper cases and all existing memos (§11) |

---

## 11. Agentic triage pipeline (`src/09_agentic_pipeline.py`)

```mermaid
flowchart LR
  A[BRSR XBRL filing] --> B[Extractor agent<br/>LLM, fixed JSON schema]
  B --> C[Verifier<br/>deterministic tools]
  C --> D[Scorer<br/>XGBoost GRS + SHAP]
  D --> E[Explainer agent<br/>LLM, read-only tools]
  E --> F{Grounding guard<br/>rules}
  F -- pass --> G[Auditor memo<br/>+ hash-stamped audit trail]
  F -- fail --> H[Deterministic template memo]
  H --> G
```

| Role | Who | Constraint (why it is safe to deploy) |
|---|---|---|
| Extractor | Claude (`claude-opus-5`) or offline rules | May only fill a schema: BRSR Core attribute (9 enums), NGRBC principle (P1–P9), claim type, quantified / baseline / deadline flags |
| Verifier | Python tools, no LLM | KPIs vs sector medians, restatements, intensity arithmetic, numeric claim checks |
| Scorer | XGBoost + TreeSHAP | **The LLM never produces or changes the score** |
| Explainer | Claude with 4 read-only tools | Must cite evidence IDs (S1…, K1…, C1…, V1…); may not make determinations |
| Grounding guard | Rules | Rejects any memo with a number absent from the evidence pack, an unknown evidence ID, or determination language ("is greenwashing", "fraudulent") → falls back to the template memo |
| Audit trail | JSON per memo | Timestamp, model file SHA-256, evidence SHA-256, guard results, full evidence pack |

This implements SEBI's 2025 AI/ML consultation themes directly: explainability (SHAP + cited evidence),
accountability (score from an auditable model, not an LLM), and auditability (hash-stamped trail).

### Example output (offline mode, `outputs/memos/PCBL_FY2025-26.md`)

> **Triage memo — PCBL Chemical Limited, FY2025-26 · GRS 100/100 · Critical** (sector: Oil, Gas & Mining)
>
> **Key risk drivers**
> - hedge_density [S1] = 0.141, 45th pct in sector (SHAP +0.949)
> - intensity_mismatch [S2] = 0.0, 10th pct (SHAP +0.935)
> - baseline_share [S3] = 0.03, 85th pct (SHAP +0.403)
> - specificity_index [S4] = 0.091, 40th pct (SHAP +0.346)
>
> **Mitigating:** size [S5] (SHAP −0.171); high-impact sector [M2] (SHAP −0.101)
>
> **Suggested procedure:** match each environmental claim to a BRSR Core KPI and confirm the calculation.
>
> **Riskiest claim [C3]:** "The Company, thus, continues to take substantial measures to reduce its GHG
> emissions across its value chain." (unquantified, no baseline, no deadline)
>
> *Grounding guard: passed · model hash `57d69e77…` · evidence hash `43f3701d…`*

**Run summary (top-5 GRS filings, FY2025-26):** 5 / 5 memos passed the grounding guard; every statement cites
an evidence ID; procedures are suggested only when the filing's own evidence supports them (e.g. no
recompute-intensity step when reported and recomputed intensity already agree).

### Claude-authored memo (same evidence pack, same guard)

`--mode llm` calls the unattended Claude API and needs credentials this environment doesn't have. As a
substitute that still exercises the real design — an LLM performing only the Extractor and Explainer
roles, everything else identical — Claude Opus 5 authored a memo for the same PCBL filing directly, from
the same evidence pack the Explainer's tools would return, with no access to write the score or the
underlying data. `src/09b_llm_memo.py` then puts that output through the unmodified grounding guard,
renderer and audit trail (`outputs/memos/PCBL_FY2025-26_llm.md`). This is a human-in-the-loop stand-in for
the API path, not a run of it, and is labelled as such in the memo's own audit trail (`mode_used`).

> **Key risk drivers** (excerpt)
> - *Emission intensity far above sector and moving the wrong way* [K1, K2, K3] — Scope 1+2 intensity is
>   181.9162 tCO2e/₹cr vs a sector median of 24.8921 (K1); the YoY change is +0.1249 log points while the
>   sector median fell −0.0267 (K2); renewable share is 0.0 vs sector median 0.0494 (K3).
> - *Large prior-year restatement, and BRSR Core is not assured* [K6, K8, K9] — restated 3.7227 log points
>   against a sector median of 0.0 (K6); Core unassured (K8 = 0) though GHG data are independently assessed (K9 = 1).
> - *This year's narrative is almost identical to last year's* [S6] — cross-year similarity 0.993, 90th
>   percentile in sector — claims are largely carried-over text.
>
> **Suggested procedures:** reconcile the 3.7227 log-point restatement across the BRSR and financial
> statements; obtain the calculation behind the 181.9162 tCO2e/₹cr intensity; ask management for the
> quantity, baseline and date implied by each of the eight reviewed claims.

**Template vs Claude, same filing:** the template lists SHAP drivers as data points ("hedge_density = 0.141,
45th percentile, SHAP +0.949"); Claude's memo reads as an auditor's reasoning — it combines the KPI evidence
(intensity, restatement, assurance) with the claim evidence (no claim states a number) into a single
narrative, and only proposes procedures the evidence supports (no "recompute the intensity" step, because
K7 already shows reported and recomputed intensity agree). Both cite only evidence IDs; both passed the guard.

**A guard bug found and fixed by this exercise:** the first version of the numeric check tolerated any
difference up to 0.051, so a tampered memo stating "hedging density is 0.15" (true value 0.141) passed
undetected — a real gap in a control the report was about to describe as reliable. Verified by seven
negative-control cases (invented numbers, wrong KPI values, fabricated citations, determination language,
and this near-miss) before and after the fix; tolerance is now 0.006 or 0.3%, wide enough for two-decimal
rounding and no wider. All 5 existing offline memos and the Claude memo were re-verified to still pass.

---

## 12. Limitations (state these on the slide)

1. **No human-coded ground truth exists for BRSR.** The label is a data-derived talk–walk gap, not an
   adjudicated finding. A 150-filing double-coded validation sample (inter-coder κ) is the next step.
2. **Measurability bias.** WALK can only use KPIs a firm reports; fuller reporters are measured on more dimensions.
3. **Intensity per ₹ turnover** mixes price and volume effects; physical-output intensities are not consistently tagged.
4. **Claim detector recall is 0.58** at the default threshold → claim counts are conservative.
5. **Revisions are invisible**: the NSE API serves only the latest version of each filing.
6. **Standalone vs consolidated** boundaries are not always explicit in XBRL.
7. **Gaming risk**: publishing lexical rules invites rewording; the model should be refreshed and features rotated.
8. **English-only** NLP; mixed Hindi-English disclosures are not handled.
9. **Moderate discrimination (AUC ≈ 0.70).** Adequate for ranking a review queue, not for individual determinations.
10. **No forecast of emissions.** The GRS predicts persistence of the talk–walk gap but not next-year intensity
    rises (AUC 0.50); next-year change is dominated by mean reversion.
11. **Assurance data exist only from FY23-24**; assurance features are missing in the first year.

---

## 13. Figure → slide map

| Slide | Figure | Message |
|---|---|---|
| Problem & data | — (tables §1) | 4,713 mandatory filings, 1.8M tagged facts |
| Data quality | F07 + §2 table | 1 in 10 filings mis-tags turnover; Benford conforms |
| Disclosure trends | F01 | Talk +59%, vagueness flat |
| Performance & assurance | F02 | Intensity −24%, energy intensity +14%; assurance 0 → 44% |
| Sector view | F03 | Where claims are specific vs vague |
| Decoupling | F08 | ρ(talk, walk) = 0.04 |
| Risk features | F04, F06 | Puffery/aspiration ↑ gap; small effects |
| Claim verification | T14 | 22% of checkable % claims contradicted |
| Model comparison | T15 table (§9.1) | GRS AUC 0.695 vs 0.60 baseline; out-of-time 0.69 |
| What drives the score | F09 | Integrity (intensity mismatch) + language (specificity, hedging, puffery) |
| Direction of effects | F10, F11 | Learned, not assumed — theory-imposed directions cost 0.07 AUC |
| Can we trust the explanation? | F12 + §9.4 table | Faithful (deletion test), stable (ρ 0.94), agrees with glass-box EBM (τ 0.81) |
| Triage value & validity | F13 + §9.5–9.6 | Critical band 48% vs Low 11%; gaps persist next year; not an emissions forecast |
| One filing, explained | F14 + memo (§11) | SHAP waterfall → auditor memo with cited evidence |
| Agentic pipeline | Architecture diagram (§11) | LLM constrained to extraction + explanation |
| Limitations & next steps | §12 | Human-coded validation sample is the next milestone |

---

## 14. Reproducibility

See `README.md` for the full pipeline. Runtime on an 8 GB MacBook: download ≈ 10 min, ClimateBERT tagging
≈ 60 min (CPU), everything else < 20 min.
