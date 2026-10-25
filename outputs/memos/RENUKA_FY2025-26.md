# Triage memo — Shree Renuka Sugars Limited (RENUKA), FY2025-26

**GRS 100/100 · Critical** · sector: Agri & Food · mode: offline · evidence hash `fbd3d737050f334a`

> Shree Renuka Sugars Limited (FY2025-26): GRS 100/100 — Critical triage priority within Agri & Food.

## Key risk drivers
- **intensity_mismatch** [S1] — |log10(reported ÷ recomputed intensity)| off a power of ten = 0.0, 5th percentile in sector (SHAP +0.813).
- **hedge_density** [S2] — Hedging words per 100 claim words = 0.214, 43th percentile in sector (SHAP +0.368).
- **vagueness_ratio** [S4] — Share of environmental claims that are hedged/aspirational/puffed and unquantified = 0.588, 75th percentile in sector (SHAP +0.167).
- **cb_specificity** [S5] — ClimateBERT specificity: share of claims classified specific = 0.588, 71th percentile in sector (SHAP +0.156).

## Mitigating factors
- **log_turnover** [S3] — log10 turnover (₹ crore) — size control = 3.931, 77th percentile in sector (SHAP -0.207).
- **aspiration_density** [M2] — Aspirational ('strive', 'journey', 'committed to') words per 100 claim words = 2.141, 59th percentile in sector (SHAP -0.077).

## Suggested assurance procedures
1. Request quantified support (baseline, unit, period) for the hedged environmental claims listed.

## Evidence: riskiest claims
- `C1` (Water; quantified=False, hedges=0) — “We are committed to Zero Liquid Discharge and generate a significant portion of our energy from bagasse, enabling us to make productive use of renewable biomass while reducing carbon emissions.”
- `C2` (Waste & circularity; quantified=False, hedges=0) — “The Company adopts a systematic approach for the management of hazardous waste, with a focus on reuse, recovery, and environmentally sound disposal.”
- `C3` (Biodiversity & land; quantified=False, hedges=0) — “Through this ongoing afforestation and green belt development programme, Shree Renuka Sugars Limited remains committed to reducing its environmental footprint, enhancing natural carbon sinks, and supporting its long-term decarbonisation and sustainability objectives.”
- `C4` (Energy; quantified=False, hedges=0) — “In the future, we will strive to further enhance the efficiency of our energy and resources consumption, implement practical and innovative solutions, and grow our sustainability efforts.”
- `C5` (Waste & circularity; quantified=False, hedges=0) — “We strive to play our part in India's energy security and sustainability goals by producing ethanol responsibly, operating efficiently and continuing to engage with farmers, while creating a responsible and resilient business for the future.”

## Limitations
- The GRS is a statistical triage signal, not a finding of greenwashing or intent.
- Labels are derived from sector-relative talk–performance gaps, not from adjudicated cases.
- Scores rank filings within a fiscal year; they are not comparable as absolute probabilities across years.

_Grounding guard: passed_