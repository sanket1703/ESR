# Explainable Greenwashing Risk Score (GRS) for India's BRSR disclosures

Research-in-progress codebase for designing and validating an explainable, statistically grounded
Greenwashing Risk Score over SEBI Business Responsibility and Sustainability Reports (BRSR).

**Main results and presentation-ready numbers:** [`RESULTS.md`](RESULTS.md)

## Data provenance

| Source | What | Access |
|---|---|---|
| NSE corporate filings API `api/corporate-bussiness-sustainabilitiy` | Filing index + XBRL instance for every BRSR filed with NSE, FY2022-23 → FY2025-26 | Public, no login; filtered by submission date |
| SEBI BRSR XBRL taxonomy (2023 → 2026-02-28 versions) | Element definitions for all ~600 BRSR data points | Referenced in each instance |
| ClimateBERT `environmental_claims` (Stammbach et al., 2023) | 2,647 expert-labelled environmental-claim sentences | HuggingFace, MIT |
| ClimateBERT commitment / specificity / sentiment corpora (Bingler et al.) | Held-out test sets to validate the sentence classifiers | HuggingFace |

Raw XBRL files are stored gzip-compressed in `data/raw/xbrl/` (≈200 MB, 4,723 filings).

## Pipeline

| Step | Script | Output |
|---|---|---|
| 0 | `src/01_download_xbrl.py` | `data/interim/filing_index.csv`, `data/raw/xbrl/*.xml.gz` |
| 1a | `src/02_parse_xbrl.py` | long fact table, narrative text blocks, NIC codes |
| 2a | `src/03_kpi_panel.py` | unit-normalised KPI panel, intensities, restatements, Benford, assurance, sector z-scores |
| 1b/2b | `src/04_text_features.py` | ClimateBERT sentence tags, vagueness / specificity / commitment features |
| 2c | `src/05_consistency_verification.py` | cross-year similarity, boilerplate, numeric claim verification |
| 3a | `src/06_build_dataset.py` | TALK / WALK / GAP, DECOUPLED and BROKEN_PROMISE labels |
| 3b | `src/07_statistics.py` | descriptive statistics, hypothesis tests, panel regressions, figures F01–F08 |
| 3c | `src/08_model_xai.py` | XGBoost/EBM/logit comparison, SHAP & xAI audit, GRS scores, figures F09–F14 |
| 3d | `src/08b_robustness.py` | construct validity (TALK vs WALK vs GAP), size-adjusted label, threshold sensitivity → T21, `outputs/robustness.json` |
| 4 | `src/09_agentic_pipeline.py` | auditor triage memos + audit trails in `outputs/memos/` |

Run logs are written to `outputs/log_07_statistics.txt`, `outputs/log_08_model.txt`, `outputs/log_08b_robustness.txt`.

```bash
uv venv --python 3.13 .venv
uv pip install --python .venv/bin/python pandas numpy scipy scikit-learn statsmodels linearmodels xgboost shap \
    interpret matplotlib lxml pyarrow transformers torch sentence-transformers anthropic
for s in 01_download_xbrl 02_parse_xbrl 03_kpi_panel 04_text_features 05_consistency_verification \
         06_build_dataset 07_statistics 08_model_xai; do .venv/bin/python src/$s.py; done
.venv/bin/python src/09_agentic_pipeline.py --top 5 --fy FY2025-26          # offline, deterministic
ANTHROPIC_API_KEY=... .venv/bin/python src/09_agentic_pipeline.py --top 5 --mode llm   # Claude-assisted
```

## Outputs

- `outputs/figures/` — F01–F14 PNGs (presentation-ready)
- `outputs/tables/` — T1–T20 CSVs backing every number
- `outputs/key_numbers.json`, `outputs/model_metrics.json`, `outputs/extractor_validation.json`
- `outputs/grs_scores.csv` — GRS, band and top SHAP drivers for every scored filing
- `outputs/memos/` — example agentic triage memos with hash-stamped audit trails
