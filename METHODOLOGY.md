# Methodology Report — Explainable Greenwashing Risk Score (GRS) for BRSR

*How the pipeline was built, which file did what, in what order, on what inputs, producing what outputs.
Every number here is reproducible by re-running the listed script against the data in `data/`.*

Companion documents: [`RESULTS.md`](RESULTS.md) (headline findings for slides) · the full analytical
report (HTML, published separately) for concept-by-concept explanation and implications.

---

## 1. Overview of the pipeline

The codebase is ten scripts, executed strictly in order because each one's output is the next one's
input. Nothing is re-derived twice; nothing is hand-edited between stages.

```
01_download_xbrl.py  →  02_parse_xbrl.py  →  03_kpi_panel.py  ─┐
                                          →  04_text_features.py ┼→ 05_consistency_verification.py
                                                                 │            │
                                                                 └───────────►06_build_dataset.py
                                                                              │
                                          07_statistics.py  ◄────────────────┤
                                          08_model_xai.py    ◄───────────────┤
                                          08b_robustness.py  ◄───────────────┤
                                          09_agentic_pipeline.py (+ 09b_llm_memo.py) ◄─ 08's output
```

| Stage | Script | Runtime (8 GB MacBook, CPU only) | Depends on |
|---|---|---|---|
| 0 | `src/01_download_xbrl.py` | ≈10 min (network-bound) | — |
| 1a | `src/02_parse_xbrl.py` | ≈21 s (8-way multiprocessing) | Stage 0 |
| 2a | `src/03_kpi_panel.py` | ≈15 s | Stage 1a |
| 1b/2b | `src/04_text_features.py` | ≈70 min (4 transformer models, CPU) | Stage 1a |
| 2c | `src/05_consistency_verification.py` | ≈20 s | Stages 2a, 1b |
| 3a | `src/06_build_dataset.py` | ≈5 s | Stages 2a, 2c |
| 3b | `src/07_statistics.py` | ≈40 s | Stage 3a |
| 3c | `src/08_model_xai.py` | ≈6–7 min | Stage 3a |
| 3d | `src/08b_robustness.py` | ≈3 min | Stage 3a |
| 4 | `src/09_agentic_pipeline.py` | seconds per filing | Stage 3c |

`src/common.py` holds shared paths, the sector map, and every regex lexicon, imported by every stage.
`src/viz.py` holds the house chart style (validated colour palette, typography, source-line convention),
imported by `07_statistics.py` and `08_model_xai.py`.

---

## 2. Stage 0 — Data acquisition (`src/01_download_xbrl.py`)

**What it does.** Calls NSE's public filings API,
`https://www.nseindia.com/api/corporate-bussiness-sustainabilitiy`, once per fiscal-year submission window
(`from_date`/`to_date` in `DD-MM-YYYY`, four windows covering 01-04-2022 through the present). Each call
returns a JSON list of filings (company, symbol, fiscal year tags, PDF URL, XBRL URL, submission/revision
dates). The four raw responses are saved as `data/raw/nse_brsr_index_sub{2023,2024,2025,2026}.json`.

**Deduplication.** SEBI's `fyFrom`/`fyTo` tags are inconsistent for a handful of filings (e.g. both equal
to the same year); the script normalises every filing to the April–March year ending `fyTo`, then keeps
the **latest submission** per (symbol, fiscal year) by comparing `submissionDate`, so a revised filing
supersedes the original. The count of submissions per key is retained as `n_submissions` — this becomes the
`revised` feature at stage 06.

**Download.** For each of the resulting 4,733 index rows (deduplicating to 4,713 unique (symbol, year)
filings), the script downloads the XBRL instance from `xbrlFile` with an 8-way thread pool, retrying up to
4 times with backoff, and stores it gzip-compressed at `data/raw/xbrl/<symbol>_<fy>.xml.gz` (≈200 MB
total). 10 filings failed permanently (HTTP 404 on NSE's own archive) and are absent from the panel.

**Output:** `data/interim/filing_index.csv` (one row per filing: symbol, company, fy, dates, n_submissions,
URLs) and 4,723 gzip-compressed XBRL files.

---

## 3. Stage 1a — XBRL parsing (`src/02_parse_xbrl.py`)

**What it does.** Parses every XBRL instance with `lxml` (namespace `in-capmkt`, SEBI's BRSR taxonomy,
schema years 2023 through 2026-02-28). For each instance:

1. Builds a context table mapping each `xbrli:context` id to a reporting period lag — `CY` (current year),
   `PY` (prior year, as re-reported inside *this* filing), `PPY` (two years prior) — by comparing the
   context's end date to the filing's own fiscal year end. This period tag is what later makes prior-year
   restatement analysis possible: the *same filing* states its own prior-year number, which can be compared
   against what was originally filed for that year.
2. Splits every fact into two streams:
   - **Numeric/short facts** → `data/interim/facts.parquet` (symbol, fy, element, period, value, unit,
     decimals) — 1,811,459 rows.
   - **Narrative facts** (`TextBlock` elements, or any element longer than 200 characters with no
     `unitRef`) → `data/interim/texts.parquet` (symbol, fy, element, period, text, HTML-unescaped and
     whitespace-normalised) — 222,557 rows.
3. Extracts each filing's principal NIC industry code by finding the business-activity context with the
   largest reported turnover share (`PercentageOfTotalTurnoverForBusinessActivities`).

Runs via `ProcessPoolExecutor` across all 4,723 files (≈21 s wall time on 8 cores).

**Output:** `data/interim/facts.parquet`, `data/interim/texts.parquet`, `data/interim/filing_meta.parquet`
(one row per filing: n_facts, n_texts, nic_code, nic_turnover_share).

---

## 4. Stage 2a — Quantitative KPI panel (`src/03_kpi_panel.py`)

**What it does.** Builds the analysis panel entirely from numbers the companies themselves tagged — no
external rating is used anywhere in this pipeline.

1. **Unit normalisation.** Twelve KPI families (Scope 1/2/3 emissions, total and renewable energy, water
   withdrawal/consumption, waste generated/recovered, turnover, paid-up capital, two reported-intensity
   metrics) are pivoted from the long fact table to one row per (symbol, fy), converting every unit variant
   (MtCO2e/tCO2e/ktCO2e, GJ/MJ/J/TJ, free-text units in the FY2022-23 taxonomy) onto a single scale.
2. **Turnover reconstruction (a material correction, documented in full in §9).** ~10% of filings tag
   Turnover in ₹ lakh, ₹ million or ₹ crore while declaring the XBRL unit as plain INR. Each filing's
   turnover is reconciled against `RevenueFromOperations` and `TotalRevenueOfTheCompany` from the *same*
   filing, or against the *same firm's* other years, by finding the power-of-ten rescaling that brings it
   within ~2.2× of a plausible reference (₹10 crore–₹12 lakh crore). Values that cannot be reconciled and
   fall outside that plausible range are set to missing rather than guessed. Every filing's `turnover_status`
   (`ok` / `rescaled` / `unverified` / `implausible` / `missing`) is retained, and
   `turnover_scale_error = 1` when the value was rescaled or is implausible — this becomes a model feature
   in its own right (a data-integrity signal), not just a cleaning step.
3. **Qualitative flags** — whether the entity claims a GHG-reduction project, independent assessment of
   GHG/energy/water data, BRSR Core assurance (harmonised across the FY2022-23 and later taxonomies, which
   use different element names for the same concept), assurance type (reasonable vs limited), Zero Liquid
   Discharge implementation, and environmental non-compliance — extracted with regex over the relevant
   XBRL elements' text values.
4. **Benford's-law screening.** For every filing, the leading digit distribution of all its numeric
   environmental facts (≥10, excluding percentages/ratios) is compared to the theoretical Benford
   distribution via Nigrini's Mean Absolute Deviation.
5. **Derived KPIs.** Scope 1+2 emissions per ₹ crore turnover, energy intensity, water intensity, renewable
   energy share, waste recovery rate, Scope 3 disclosure flag, core-KPI completeness (share of 6 KPIs
   reported non-zero).
6. **Consistency diagnostics.**
   - `intensity_mismatch`: |log₁₀(reported intensity ÷ recomputed intensity)|, rounded to the nearest power
     of ten, so a company reporting in a different but internally consistent unit is not falsely flagged —
     only genuine arithmetic disagreement is.
   - `restatement_max`: the largest |log change| between a KPI as restated in filing *t* (its own stated
     prior year) and the same KPI as *originally filed* at *t-1*, across Scope 1+2, energy and water.
   - `dlog_int_s12`: year-on-year log change in recomputed intensity, for sequential filings only.
7. **Sector mapping and sector-relative z-scores.** Each filing's principal NIC code is mapped to one of 19
   coarse sectors (`common.py: nic_to_sector`, chosen so every sector-year cell has ≥15 filers). Robust
   z-scores (median/MAD) are computed within sector × year for log-intensity metrics; rank-based
   inverse-normal scores are used for renewable share and waste recovery, which are bounded shares with a
   mass at zero.

**Output:** `data/processed/kpi_panel.parquet` — 4,713 rows × 107 columns, one row per filing.

---

## 5. Stage 1b/2b — Constrained NLP extraction (`src/04_text_features.py`)

This is the only stage where a language model touches the disclosure text, and its role is deliberately
narrow: **classification, not judgement.** No model is ever asked whether a statement is misleading.

**Sentence extraction.** Twenty BRSR narrative fields plausibly about the environment (director's statement,
GHG-reduction project description, Principle 6 notes, waste-management practices, Zero Liquid Discharge,
biodiversity impact, specific commitments/targets, etc. — full list in `04_text_features.py: ENV_BLOCKS`)
are split into sentences on a rule-based splitter (`common.py: RE_SENT_SPLIT`), keeping only 6–80-word
spans and de-duplicating identical sentences within one filing. This yields 163,961 candidate sentences.

**Sentence classifiers (all pre-trained, peer-reviewed, unmodified):**

| Model | Role | Applied to |
|---|---|---|
| `climatebert/environmental-claims` (Stammbach et al., 2023) | Is this sentence an environmental claim? | all 163,961 sentences |
| `climatebert/distilroberta-base-climate-commitment` (Bingler et al.) | Is this a commitment? | all sentences |
| `climatebert/distilroberta-base-climate-specificity` (Bingler et al.) | Is this claim specific? | only sentences flagged as claims |
| `climatebert/distilroberta-base-climate-sentiment` (Bingler et al.) | Risk / neutral / opportunity framing | only sentences flagged as claims |

Every classifier is run on CPU with fixed-length token buckets (`BUCKET = 16`), sorted by length before
batching — this was a deliberate engineering choice: on this 8 GB machine, Apple's MPS backend stalled
under memory pressure (measured 25 sentences/s) versus 162 sentences/s on CPU with bucketed batching, so
CPU was used throughout. Total tagging time ≈70 minutes for 163,961 + 43,816 sentences across four models.

**Validation against held-out expert labels.** Each classifier is scored on its own official ClimateBERT
test split (`data/raw/env_claims/test.parquet` and `data/raw/cb_climate_*/test.parquet`) *before* being
applied to BRSR text, and the result is cached to `outputs/extractor_validation.json`:

| Classifier | Test n | Accuracy | F1 |
|---|---|---|---|
| Environmental claim | 265 | 0.876 | 0.703 (precision 0.89, recall 0.58) |
| Commitment | 320 | 0.803 | 0.727 |
| Specificity | 320 | 0.781 | 0.667 |
| Sentiment (3-class) | 320 | 0.797 | 0.784 (macro) |

*A labelling bug was caught here and fixed*: the sentiment dataset card orders classes as
{0: risk, 1: neutral, 2: opportunity} while the model's own config orders them {0: opportunity, 1: neutral,
2: risk} — the reverse. Comparing raw label indices without remapping gave 37% accuracy; after aligning the
two label orders the true accuracy is 79.7%. `04_text_features.py: validate_extractor` applies the fix.

**Environmental claim definition.** A sentence counts as an "environmental claim" only if the claim
detector fires (probability ≥ 0.5) **and** it matches an environmental keyword regex (`common.py: RE_ENV`).
The detector alone also fires on generic social "positive impact" language in director's letters; the
keyword filter removes that false-positive class. This yields **43,816 environmental claims**.

**Lexical tagging (fully auditable regex, no model).** Every sentence is scored for:
- `hedge` / `aspire` / `puff` — counts of hedging words (Loughran–McDonald-style uncertainty terms,
  qualifiers like "wherever possible"), aspirational language ("strive", "committed to", "journey towards"),
  and puffery/superlatives ("best-in-class", "significant", "green future") — full lexicons in `common.py`.
- `quant` — contains a number with a real unit (%, tCO2e, GJ, kL, crore, …), using a regex validated with a
  small unit-test suite embedded in the pipeline run (`04_text_features.py`'s inline regex check).
- `has_year`, `baseline`, `future` — contains a fiscal-year reference, a baseline/comparison phrase, or
  forward-looking language.
- `specific_lex` = has a quantity with a unit, OR a number anchored to a year/baseline.
- `vague_lex` = uses hedge/aspiration/puffery language AND carries no quantity.

**Topic mapping.** Each claim is assigned to one of 7 BRSR Core topics (GHG emissions, Energy, Water, Waste
& circularity, Biodiversity & land, Air & pollution, Governance & policy) by cosine similarity between the
claim's sentence embedding (`sentence-transformers/all-MiniLM-L6-v2`) and a short topic description — a
constrained mapping, not open-ended generation.

**Aggregation to filing level.** For every (symbol, fy), the sentence-level tags are aggregated into the
thesis's four feature families: vagueness ratio, specificity index, hedge/puffery/aspiration density (per
100 claim words), commitment share and unquantified-commitment share, baseline share, opportunity-tone
share, and topic mix.

**Output:** `data/interim/sentences.parquet` (163,961 rows, one per candidate sentence, all lexical +
model tags), `data/interim/sentence_embeddings.npy` (float16 MiniLM embeddings), and
`data/processed/text_features_basic.parquet` (4,691 filings × 15 aggregated features).

---

## 6. Stage 2c — Consistency and claim verification (`src/05_consistency_verification.py`)

**Cross-year narrative similarity.** For each filing, the mean of its environmental sentence embeddings is
compared (cosine similarity) to the same firm's mean embedding the *previous* fiscal year → `cross_year_sim`.

**Verbatim carry-over.** Sentences are lower-cased and stripped of punctuation; the share of this year's
normalised sentences that appear identically in the firm's own prior-year filing → `verbatim_carryover`.

**Cross-firm boilerplate.** For each fiscal year, sentences are grouped by their normalised text across
*all* companies; a sentence found in ≥6 different companies' filings in the same year is flagged as
boilerplate → `boilerplate_share` per filing.

**Numeric claim verification.** Every claim sentence is scanned for a stated percentage reduction (regex
`RED`, e.g. "reduced by 12%", "18% decrease") in emissions, energy or water, excluding claims anchored to an
older multi-year baseline, a future target, or a cumulative period (regex `OLD_BASE`) — a claim about
"reducing emissions 30% by 2030" is not something this year's single-year XBRL data can confirm or refute.
For the remaining "checkable" claims, the stated direction is compared against the **same filing's own
tagged data** on two independent bases: the absolute year-on-year change (Scope 1+2, energy, or water) and
the reported year-on-year change in emission/energy intensity per ₹ turnover. A claim is marked
**contradicted** only if *both* bases show the metric rising by more than 2% — requiring agreement on both
bases (rather than either alone) was a deliberate tightening made after an earlier version flagged 33% of
claims as contradicted using the absolute basis only; requiring both dropped this to the reported 22%,
which is the number carried into the results.

**Output:** `data/processed/claim_checks.parquet` (475 numeric reduction claims with topic, claimed
percentage, actual change, and status) and `data/processed/text_features.parquet` (the stage-04 features
merged with cross_year_sim, verbatim_carryover, boilerplate_share, and claim_contradiction_rate).

---

## 7. Stage 3a — Analysis dataset and labels (`src/06_build_dataset.py`)

There is no public, human-coded greenwashing label for BRSR filings. The label is therefore constructed
from observable data, following the standard operationalisation of greenwashing as **decoupling** between
disclosure and performance (Delmas & Burbano, 2011; Yu, Van Luu & Chen, 2020):

1. **TALK** (sector-year standardised): claim share, commitment share, opportunity-tone share, log claim
   volume, plus a small bonus for claiming a GHG-reduction project.
2. **WALK** (sector-year standardised): −emission intensity, −energy intensity, −water intensity, renewable
   share, waste recovery, −year-on-year intensity trend — averaged only when ≥3 of the 6 components are
   observable.
3. **GAP = TALK_z − WALK_z**, standardised within fiscal year. **DECOUPLED** = 1 if a filing's GAP is in the
   top 20% for its fiscal year (the primary label used throughout).
4. **Forward label (`BROKEN_PROMISE`)**, used only for external validation, never for training: among firms
   that claimed a GHG-reduction project or whose claims skew toward GHG topics, whether their sector-
   adjusted emission intensity *rose* the following year.
5. **Size-adjusted robustness label (`DECOUPLED_SA`)**: WALK is re-benchmarked against same-year peers in
   the same turnover decile (non-parametric peer demeaning, not a linear residual — an earlier linear
   version over-corrected and *introduced* a positive size correlation) before computing GAP_SA and the
   top-20% flag. Used only in the robustness stage (08b) to check the main result is not a size artifact.

**Analysis sample restriction:** a filing enters the modelling sample only if it has ≥3 environmental
claims and a computable WALK score (≥3 of 6 performance components) — 3,771 filings, 1,211 firms.

**The 22-feature model input set is fixed here** (`FEATURES` dict, with each feature's plain-English
description written into `data/processed/feature_dictionary.csv`) and **deliberately excludes every input
to TALK or WALK** — the model must learn the gap from *how* firms write and report, not from what the label
itself is built from.

**Output:** `data/processed/analysis_dataset.parquet` (3,771 × 152 columns: all features, labels, TALK/WALK
components) and `data/processed/feature_dictionary.csv`.

---

## 8. Stage 3b — Statistical analysis (`src/07_statistics.py`)

Runs eleven analyses (A–L in the script) against the analysis dataset, writing 21 CSV tables to
`outputs/tables/` and 8 figures (F01–F08) to `outputs/figures/`, and consolidating every scalar result into
`outputs/key_numbers.json`. In order:

| # | Analysis | Method | Output |
|---|---|---|---|
| A | Coverage | Cross-tabs | T1 |
| B | Disclosure trends | Median by year (all filings) + paired Wilcoxon signed-rank on the 942-firm balanced panel (FY22-23 vs FY25-26) | T2, T3, F01 |
| C | Performance & assurance trends | Balanced-panel medians; Wilcoxon test of the median annual intensity change against zero | T4, F02 |
| D | Sector heterogeneity | Kruskal–Wallis H-test + ε² effect size across 19 sectors; Cliff's δ for high- vs low-impact sectors | T5, F03 |
| E | Univariate decoupled-vs-other | Mann–Whitney U, Cliff's δ, Benjamini–Hochberg FDR across all 22 features | T6, F04 |
| F | Correlation & VIF | Spearman correlation matrix; variance inflation factors on standardised features | T7, T8, F05 |
| G | Regressions | Pooled OLS (firm-clustered SE) and two-way (firm + year) fixed-effects panel regression of standardised GAP on all features + sector/year controls; logistic regression of DECOUPLED with average marginal effects | T9, T10, T11, F06 |
| H | Assurance within-firm | Two-way FE regression of each disclosure-quality outcome on `core_assured`, for the 290–323 firms that switch assurance status across years | T12 |
| I | Benford's law | χ² goodness-of-fit vs the theoretical first-digit distribution, overall / by year / by assurance status | F07 |
| J | Claim verification | Cross-tab of verification status by topic; worked examples exported | T13, T14 |
| K | TALK vs WALK | Spearman ρ overall and by sector | F08 |

**Statistical choices and why:** Mann–Whitney/Cliff's δ (not a t-test) because the features are skewed and
bounded; Benjamini–Hochberg FDR because 22 simultaneous tests are run; two-way fixed effects because both
firm-level unobservables (management quality, industry sub-niche) and year-level shocks (SEBI's phased
assurance mandate) could confound a pooled regression; firm-clustered standard errors throughout because
observations from the same company across years are not independent.

---

## 9. Stage 3c — Model and explainability audit (`src/08_model_xai.py`)

**Target:** `DECOUPLED`. **Features:** the 22-feature set from stage 3a (`data/processed/feature_dictionary.csv`).
**Cross-validation throughout:** 5-fold `StratifiedGroupKFold`, grouped by company symbol, so a firm's
filings never appear in both the training and test fold of the same run — this is the correct CV scheme
for panel data and is used for *every* reported metric in this stage.

**1. Model comparison.** Five models are trained out-of-fold and compared on ROC-AUC, PR-AUC and Brier
score, each with a firm-cluster bootstrap 95% CI (500 resamples, resampling whole companies, not rows):

- **XGBoost — GRS** (the production model): `max_depth=3, learning_rate=0.03, n_estimators=500,
  subsample=0.8, colsample_bytree=0.8, min_child_weight=5, reg_lambda=2.0`, **no monotone constraints**.
- **XGBoost, theory-monotone**: identical hyperparameters, but with the hypothesised effect direction for
  each feature imposed as a monotone constraint (e.g. vagueness must only ever raise risk).
- **Explainable Boosting Machine** (InterpretML, `interactions=5`) — a fully transparent generalised
  additive model, used as the glass-box benchmark for the explanation-agreement check below.
- **Logistic regression** (median-imputed, standardised, `C=0.5`).
- **Baseline: size + verbosity** — logistic regression on only `log_turnover` and log environmental word
  count, to test whether the risk score is just detecting "big, wordy filers."

*Model-choice decision, made from the data, not assumed in advance:* the theory-monotone model scores 0.07
AUC lower than the unconstrained model, because several of the pre-registered directions are empirically
wrong (e.g. sentences ClimateBERT calls "specific" are, on average, *more* common in decoupled filings, not
less — see §11 for the reading of this). **The GRS therefore uses the unconstrained model**; the
theory-monotone variant is retained and reported only as a sensitivity check
(`GRS_MONO = False` constant at the top of the script documents this decision in the code itself).

**2. Statistical validity checks:**
- **Label-permutation test**: the target is shuffled 100 times and the same CV procedure re-run each time,
  to build a null distribution of AUC under no true signal.
- **Temporal hold-out**: train on FY22-23–FY24-25, test on the unseen FY25-26 filings only.
- **Pillar ablation**: for each of the five feature pillars (linguistic quality, consistency, data
  integrity, assurance, controls), the model is re-trained with that pillar removed, and separately with
  *only* that pillar, to isolate its marginal and stand-alone contribution.

**3. SHAP explainability (TreeSHAP on the final model, fit on the full sample):**
- Global importance (mean |SHAP|), coloured by feature pillar (F09).
- Beeswarm plot showing direction and spread of each feature's effect, coloured by the feature's own
  percentile (F10).
- Dependence plots with LOWESS trend lines for the top 6 features (F11).
- Pairwise SHAP interaction values (`shap_interaction_values` on a 1,500-row sample) to quantify how much
  of total attribution is genuinely interactive rather than additive.

**4. Explanation-quality audit (the "does the xAI actually work" section):**
- **Cross-method agreement**: Kendall's τ between four independent importance rankings — SHAP, the EBM's
  own term importances, permutation importance (computed per CV fold, out-of-fold), and logistic-regression
  |β|.
- **Fold stability**: Spearman correlation of the per-fold mean |SHAP| importance vector across all 10
  fold pairs from the 5-fold CV.
- **Faithfulness (deletion test)**: features are neutralised (set to the training median) one at a time, in
  SHAP-importance order, and the model is re-scored out-of-fold after each removal; compared against the
  mean of 5 random-order removal sequences. A faithful explanation should degrade the model fastest when it
  removes what it itself ranks as most important.

**5. GRS construction, calibration, and external validity:**
- `GRS_prob` = out-of-fold predicted probability from the CV loop; `GRS` = that probability's percentile
  rank *within the same fiscal year* (0–100), banded into Low/Moderate/High/Critical at the 50th/80th/95th
  percentiles.
- **Calibration**: reliability curve (10 quantile bins) and Brier score.
- **Forward "broken promise" test**: AUC of GRS against the never-trained-on forward label, plus a logistic
  regression controlling for the firm's *current* intensity level and trend, to separate a genuine forward
  signal from ordinary mean reversion.
- **Persistence test**: does GRS(t) predict DECOUPLED(t+1) *beyond* DECOUPLED(t) itself — a logistic
  regression of next-year decoupling on GRS(t)/10 and DECOUPLED(t), with year fixed effects.

**6. Actionable counterfactuals.** For every filing in the top 5% of predicted risk, a greedy search over a
constrained action set (raise specificity/baseline/KPI-completeness to the training's 75th percentile;
lower vagueness/hedging/puffery/unquantified-commitments to the 25th percentile; flip binary assurance
flags) finds the smallest sequence of realistic disclosure changes that would move the filing's score below
the top-20% triage threshold, re-scoring the real trained model after each proposed change (not a linear
approximation).

**7. Local explanations.** For three representative filings (highest score, median score, lowest score),
individual SHAP waterfalls are rendered (F14) and the underlying evidence is what stage 4's agentic pipeline
later cites.

**Output:** `outputs/model_metrics.json` (every scalar above), `outputs/tables/T15`–`T20`,
`outputs/figures/F09`–`F14`, `data/processed/grs_scores.parquet` + `outputs/grs_scores.csv` (per-filing GRS,
band, top SHAP drivers and mitigants for all 3,771 filings), `data/processed/shap_values.parquet`, and the
saved model file `models/grs_xgb.json`.

---

## 10. Stage 3d — Robustness and construct validity (`src/08b_robustness.py`)

Answers the question a reviewer asks first: *what is the model actually predicting?* Trains the same
unconstrained-XGBoost specification (same CV scheme) against **six different targets** —
`TALK_HIGH`, `WALK_LOW`, `DECOUPLED`, `DECOUPLED_SA` (size-adjusted), and DECOUPLED at the top-10% and
top-30% thresholds — each under **three feature sets**: all 22 features, all features except
`log_turnover`, and text-only (the 11 linguistic + consistency features alone). This 6×3 = 18-cell grid is
written to `outputs/tables/T21_robustness_label_featureset.csv` and `outputs/robustness.json`, along with:

- Cliff's δ for every feature against the size-adjusted label (a full re-run of stage 07's analysis E under
  `DECOUPLED_SA` instead of `DECOUPLED`, to check the earlier univariate directions hold up).
- Jaccard overlap between the sets of filings flagged `DECOUPLED` and `DECOUPLED_SA`.
- Spearman correlation between firm size and the size-adjusted WALK score (should be ≈0, confirming the
  peer-decile demeaning actually removed the size relationship).

---

## 11. Stage 4 — Agentic triage pipeline (`src/09_agentic_pipeline.py`, `src/09b_llm_memo.py`)

A five-role pipeline in which the LLM's authority is deliberately bounded, directly responsive to SEBI's
2025 AI/ML consultation paper's emphasis on explainability, accountability and auditability:

1. **Extractor** (`ExtractorAgent`): given a claim sentence, fills a fixed Pydantic schema
   (`ClaimTag`: BRSR Core attribute from a 9-item enum, NGRBC principle P1–P9, claim type, three booleans).
   Runs either as an LLM call constrained by `output_format=ClaimTags` (Claude, `messages.parse`,
   server-side refusal fallback enabled) or as deterministic keyword rules in offline mode — both paths
   share the same schema, so downstream code cannot tell which produced a given tag.
2. **Verifier** (`EvidenceStore`): pure Python, no LLM. Assembles the evidence pack a memo will be built
   from — the filing's GRS and top SHAP drivers, its KPIs against sector medians, its riskiest claim
   sentences, and any numeric-claim verification results — each item tagged with a stable evidence ID
   (`S1…`, `K1…`, `C1…`, `V1…`).
3. **Scorer**: the saved `models/grs_xgb.json` XGBoost model. **The LLM never produces or adjusts the
   score at any point in this pipeline.**
4. **Explainer** (`ExplainerAgent`): in `llm` mode, a Claude tool-use loop with four read-only tools
   (`get_score_drivers`, `get_kpis`, `get_claims`, `get_claim_verifications`) investigates the evidence,
   then writes a memo constrained to the `AuditorMemo` schema (headline, cited key drivers, cited
   mitigating factors, suggested procedures, limitations); in `offline` mode, a deterministic template
   assembles the same schema directly from the SHAP drivers.
5. **Grounding guard** (`grounding_guard`): a rule-based check applied to *every* memo regardless of which
   mode produced it — rejects a memo if it contains a number not present in the evidence pack (beyond a
   0.006-absolute / 0.3%-relative tolerance for rounding), cites an evidence ID that doesn't exist in the
   pack, or uses determination language ("is greenwashing", "fraudulent", "deliberately mislead"). A memo
   that fails is discarded and replaced by the deterministic template, and both the failure and the
   replacement are recorded in the run's audit trail.

**Audit trail.** Every memo run writes a JSON file recording: timestamp, requested vs actual mode, model
file SHA-256, evidence-pack SHA-256, and the guard's verdict — alongside the full evidence pack and the
final memo, so any output is independently re-checkable.

**Execution in this project.** `09_agentic_pipeline.py --mode offline` was run for the top-5 GRS filings in
FY2025-26 (all 5 passed the grounding guard on the first attempt). The unattended `--mode llm` path (calling
the Anthropic API directly) requires credentials not present in this environment and was not executed as a
batch process; `09b_llm_memo.py` instead accepts a memo authored directly by a Claude model *within* a
Claude Code session — performing exactly the Extractor and Explainer roles the unattended path would — and
puts it through the identical grounding guard, renderer and audit trail. One such memo (PCBL Chemical
Limited, FY2025-26) is included in `outputs/memos/PCBL_FY2025-26_llm.md`.

**A guard bug found by this exercise.** The grounding guard's numeric tolerance was originally 0.051
absolute — loose enough that a deliberately tampered memo stating "hedging density is 0.15" (true value
0.141) passed undetected in a negative-control test. The tolerance was tightened to 0.006 absolute / 0.3%
relative (covering legitimate two-decimal rounding, nothing wider) and re-verified against seven
negative-control cases — invented numbers, wrong KPI values, fabricated citations, determination language,
the original near-miss, and two legitimate-rounding cases that must still pass — plus every existing
offline-mode memo, before being accepted into the pipeline.

---

## 12. Data sources — full detail

| Source | Used for | Access method | License/terms |
|---|---|---|---|
| NSE `api/corporate-bussiness-sustainabilitiy` | Filing index + XBRL instances | Public HTTP GET, no auth | NSE public data |
| SEBI BRSR XBRL taxonomy (in-capmkt, 2023–2026-02-28 versions) | Element definitions | Embedded schema reference in each instance | Public regulatory taxonomy |
| `climatebert/environmental-claims` (Stammbach, Webersinke, Kraus, Bingler, Leippold, 2023) | Claim detection | HuggingFace, MIT | Peer-reviewed (arXiv 2209.00507) |
| `climatebert/distilroberta-base-climate-{commitment,specificity,sentiment}` (Bingler, Kraus, Leippold, Webersinke) | Commitment/specificity/sentiment classification | HuggingFace | Peer-reviewed |
| `sentence-transformers/all-MiniLM-L6-v2` | Sentence embeddings for cross-year similarity and topic mapping | HuggingFace | Apache 2.0 |

No proprietary or paid ESG rating is used anywhere in this pipeline; all "walk" (performance) data comes
from the companies' own XBRL-tagged disclosures.

---

## 13. Environment and reproducibility notes

- Python 3.13 virtual environment (`uv venv`), packages: pandas, numpy, scipy, scikit-learn, statsmodels,
  linearmodels, xgboost, shap, interpret, matplotlib, lxml, pyarrow, transformers, torch,
  sentence-transformers, pydantic, anthropic.
- Developed on an 8 GB RAM MacBook. Apple's MPS GPU backend was found to stall under memory pressure for
  the transformer tagging stage (measured 25 sentences/s vs 162 sentences/s on CPU with length-bucketed
  batching); stage 04 therefore forces CPU execution (`common.py`/`04_text_features.py`:
  `torch.set_num_threads`, fixed-length token buckets).
- Every stage checkpoints its output to `data/interim/` or `data/processed/`; re-running a script that
  finds its output already on disk with a matching input timestamp is a no-op for the expensive stages
  (notably the four transformer models in stage 04, cached per-model to `data/interim/sent_*.parquet`).
- Full run logs are kept at `outputs/log_07_statistics.txt`, `outputs/log_08_model.txt`,
  `outputs/log_08b_robustness.txt` for exact reproducibility checks.

---

## 14. Corrections made during the analysis (transparency log)

Five issues were found and fixed while building this pipeline; each is described in the script comments at
the point of the fix, and summarised here because they materially changed reported numbers:

| # | Issue | Where found | Effect before fix | Fix |
|---|---|---|---|---|
| 1 | Turnover XBRL-tagged in the wrong unit scale for ~10% of filings | `03_kpi_panel.py` | Spurious size effect; an early model run reached AUC 0.78 driven almost entirely by mis-scaled turnover | Reconciled against revenue fields + own-firm history; flagged as `turnover_scale_error` feature |
| 2 | Quantity regex failed to match numbers immediately followed by "%" with no space | `common.py: RE_QUANT` | Specificity index understated (7.8% vs the corrected 13.4%) | Regex rewritten and unit-tested against 15 positive/negative examples before re-use |
| 3 | Linear size adjustment over-corrected the size-adjusted WALK label | `06_build_dataset.py` | Introduced a *positive* size correlation (ρ = +0.19) where none should exist | Replaced with non-parametric peer-decile demeaning (ρ = −0.007 after the fix) |
| 4 | ClimateBERT sentiment model's label order compared against the wrong dataset label order | `04_text_features.py: validate_extractor` | Reported accuracy 37% (near chance) | Labels remapped per the model config vs dataset card; corrected accuracy 79.7% |
| 5 | Numeric claim contradiction check used only the absolute year-on-year change | `05_consistency_verification.py` | 33% of checkable claims flagged "contradicted" | Now requires agreement on both the absolute *and* the intensity basis → 22% |
| 6 | Agentic pipeline's grounding guard tolerated numeric drift up to 0.051 absolute | `09_agentic_pipeline.py: grounding_guard` | A tampered memo with a wrong value passed a negative-control test undetected | Tightened to 0.006 / 0.3%; re-verified against 7 tamper/legitimate-rounding cases |

---

## 15. What each output file is, at a glance

| Path | Contents |
|---|---|
| `data/interim/filing_index.csv` | One row per filing: identifiers, dates, URLs, revision count |
| `data/interim/facts.parquet` | 1.81M numeric/short XBRL facts |
| `data/interim/texts.parquet` | 222,557 narrative text blocks |
| `data/interim/sentences.parquet` | 163,961 candidate environmental sentences with all lexical + model tags |
| `data/processed/kpi_panel.parquet` | 4,713 filings × 107 quantitative/qualitative columns |
| `data/processed/text_features.parquet` | 4,691 filings × text-derived features |
| `data/processed/claim_checks.parquet` | 475 numeric reduction claims with verification status |
| `data/processed/analysis_dataset.parquet` | 3,771 filings × 152 columns: the modelling sample |
| `data/processed/grs_scores.parquet` / `outputs/grs_scores.csv` | Per-filing GRS, band, drivers for every scored filing |
| `models/grs_xgb.json` | The trained GRS model (XGBoost, native format) |
| `outputs/key_numbers.json` | Every statistical-analysis scalar (stage 07) |
| `outputs/model_metrics.json` | Every model/xAI scalar (stage 08) |
| `outputs/robustness.json` | The 6×3 label/feature-set grid and size-adjusted univariate results (stage 08b) |
| `outputs/extractor_validation.json` | Held-out accuracy/F1 for each NLP classifier |
| `outputs/tables/T1`–`T21` | Every table underlying the report, as CSV |
| `outputs/figures/F01`–`F14` | Every chart, as PNG |
| `outputs/memos/*.md` / `*.json` | Agentic triage memos with full audit trails |
