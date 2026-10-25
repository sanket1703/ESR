# Triage memo — Valiant Organics Limited (VALIANTORG), FY2025-26

**GRS 100/100 · Critical** · sector: Chemicals & Plastics · mode: offline · evidence hash `11f1e0e05fb257e9`

> Valiant Organics Limited (FY2025-26): GRS 100/100 — Critical triage priority within Chemicals & Plastics.

## Key risk drivers
- **intensity_mismatch** [S1] — |log10(reported ÷ recomputed intensity)| off a power of ten = 0.0, 5th percentile in sector (SHAP +0.924).
- **hedge_density** [S2] — Hedging words per 100 claim words = 0.242, 47th percentile in sector (SHAP +0.426).
- **puffery_density** [S3] — Puffery / unqualified superlatives per 100 claim words = 0.242, 21th percentile in sector (SHAP +0.350).
- **cross_year_sim** [S4] — Embedding cosine similarity to own previous-year narrative = 0.955, 40th percentile in sector (SHAP +0.228).

## Mitigating factors
- **cb_specificity** [M1] — ClimateBERT specificity: share of claims classified specific = 0.31, 18th percentile in sector (SHAP -0.207).
- **high_impact** [M2] — High-impact sector (oil & gas, cement, metals, power, chemicals, paper, textiles) = 1.0, 0th percentile in sector (SHAP -0.100).

## Suggested assurance procedures
1. Perform standard BRSR Core assurance procedures on Principle 6 disclosures.

## Evidence: riskiest claims
- `C1` (Water; quantified=False, hedges=0) — “The Company remains committed to continuously enhancing its water management practices through process optimization, infrastructure improvements, and increased reuse of treated water wherever operationally feasible.”
- `C2` (Water; quantified=False, hedges=0) — “These initiatives have enhanced wastewater treatment efficiency, improved water recycling and strengthened compliance with applicable environmental requirements.”
- `C3` (Biodiversity & land; quantified=False, hedges=1) — “Development of greenbelt areas at manufacturing facilities, including approximately 15,500 sq. metres at Jhagadia Unit 2 and an additional 500 sq. metres at another manufacturing location, contributing to carbon sequestration, biodiversity enhancement and improved environmental performance.”
- `C4` (Water; quantified=False, hedges=0) — “Key efforts included enhancing resource efficiency, strengthening water conservation and Zero Liquid Discharge (ZLD) infrastructure, improving waste management practices, increasing renewable energy adoption, and implementing process improvements aimed at reducing emissions and optimizing operational performance.”
- `C5` (Waste & circularity; quantified=False, hedges=0) — “The Company also continues to implement initiatives to minimise the use and impact of hazardous chemicals through process optimisation, efficient manufacturing technologies and improved process controls.”

## Limitations
- The GRS is a statistical triage signal, not a finding of greenwashing or intent.
- Labels are derived from sector-relative talk–performance gaps, not from adjudicated cases.
- Scores rank filings within a fiscal year; they are not comparable as absolute probabilities across years.

_Grounding guard: passed_