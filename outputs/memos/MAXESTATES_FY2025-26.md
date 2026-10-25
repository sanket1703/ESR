# Triage memo — MAX ESTATES LIMITED (MAXESTATES), FY2025-26

**GRS 100/100 · Critical** · sector: Construction & Real Estate · mode: offline · evidence hash `92afc9f30a52bccb`

> MAX ESTATES LIMITED (FY2025-26): GRS 100/100 — Critical triage priority within Construction & Real Estate.

## Key risk drivers
- **log_turnover** [S1] — log10 turnover (₹ crore) — size control = 1.744, 5th percentile in sector (SHAP +1.616).
- **intensity_mismatch** [S2] — |log10(reported ÷ recomputed intensity)| off a power of ten = 0.444, 89th percentile in sector (SHAP +0.400).
- **hedge_density** [S3] — Hedging words per 100 claim words = 0.321, 48th percentile in sector (SHAP +0.374).
- **cross_year_sim** [S4] — Embedding cosine similarity to own previous-year narrative = 0.979, 70th percentile in sector (SHAP +0.166).

## Mitigating factors
- **verbatim_carryover** [M1] — Share of sentences copied verbatim from own previous year = 0.349, 60th percentile in sector (SHAP -0.088).
- **aspiration_density** [M2] — Aspirational ('strive', 'journey', 'committed to') words per 100 claim words = 1.713, 63th percentile in sector (SHAP -0.027).

## Suggested assurance procedures
1. Recompute emission intensity from Scope 1+2 and turnover; reconcile to the reported figure.

## Evidence: riskiest claims
- `C1` (Governance & policy; quantified=False, hedges=0) — “Our actions are aligned with the global Sustainable Development Goals (SDGs), as we endeavor to set a new standard for responsible development in the real estate sector.”
- `C2` (Water; quantified=False, hedges=0) — “Innovative building designs can significantly reduce water consumption through the incorporation of efficient fixtures and water reuse systems.”
- `C3` (Governance & policy; quantified=False, hedges=0) — “Green Building Council LEED and Indian Green Building Council IGBC This comprehensive approach supports Max Estates’ long-term vision of delivering environmentally responsible developments while advancing climate resilience, operational efficiency, and sustainable value creation across its portfolio.”
- `C4` (Waste & circularity; quantified=False, hedges=0) — “Key focus areas include: » Sustainable procurement through the use of recycled, certified, and responsibly sourced materials » Resource efficiency by optimizing energy, water, and material consumption » Waste management through reduction, segregation, recycling, and landfill diversion initiatives » Carbon footprint reduction by encouraging low-emission construction practices and renewable energy a”
- `C5` (Waste & circularity; quantified=False, hedges=0) — “Continuous efforts are made to minimize environmental impact by ensuring that all waste generated is properly treated, with a strong focus on achieving zero waste to landfill.”

## Limitations
- The GRS is a statistical triage signal, not a finding of greenwashing or intent.
- Labels are derived from sector-relative talk–performance gaps, not from adjudicated cases.
- Scores rank filings within a fiscal year; they are not comparable as absolute probabilities across years.

_Grounding guard: passed_