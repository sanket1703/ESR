# Triage memo — PCBL CHEMICAL LIMITED (PCBL), FY2025-26

**GRS 100/100 · Critical** · sector: Oil, Gas & Mining · mode: llm (Claude Opus 5, in-session; not the unattended API path) · evidence hash `cba4d0f686066e10`

> PCBL Chemical Limited, FY2025-26 — GRS 99.7/100, Critical triage priority within Oil, Gas & Mining: eight environmental claims were reviewed and none states a quantity, baseline or deadline, while the filing's own KPIs show emission intensity well above the sector median and rising year on year.

## Key risk drivers
- **Environmental claims carry no verifiable quantity** [S4, C3, C7, C8] — The specificity index is 0.091 (S4), the 40th percentile in this sector, and the extractor's tags show none of the eight surfaced claims carries a number, baseline year or target date. C3 states the company 'continues to take substantial measures to reduce its GHG emissions across its value chain'; C7 and C8 describe emission and waste reductions without a magnitude or period.
- **Hedged and aspirational wording is the largest single model driver** [S1, C1, C4, C5] — Hedging density is 0.141 words per 100 claim words (S1), the 45th percentile in sector, and carries the largest attribution in this filing at 0.949 log-odds. C1 and C5 are commitment statements ('reflecting our commitment', 'reflect PCBL's commitment') and C4 describes encouraging others to adopt practices rather than an action by the company.
- **Emission intensity far above sector and moving the wrong way** [K1, K2, K3] — Scope 1+2 intensity is 181.9162 tCO2e per Rs crore against a sector median of 24.8921 (K1). The year-on-year change is 0.1249 log points while the sector median change is -0.0267 (K2), so intensity rose as peers improved. Renewable share of energy is 0.0 against a sector median of 0.0494 (K3).
- **Large prior-year restatement, and BRSR Core is not assured** [K6, K8, K9] — The largest prior-year restatement in this filing is 3.7227 log points against a sector median of 0.0 (K6), meaning a comparative figure moved by orders of magnitude between filings. BRSR Core is not assured (K8 = 0.0), although GHG data are recorded as independently assessed (K9 = 1.0).
- **This year's environmental narrative is almost identical to last year's** [S6] — Similarity to the company's own previous-year environmental narrative is 0.993 (S6), the 90th percentile in sector, so the claims above are largely carried-over text rather than a fresh description of the year's activity.

## Mitigating factors
- **Company size** [M1] — Log turnover is 3.746 (M1), the 65th percentile in sector, which lowers the modelled risk by 0.171 log-odds; larger filers in this sample tend to disclose more completely.
- **Sector benchmark already accounts for a high-impact industry** [M2] — The filing belongs to a high-impact sector (M2 = 1.0), which lowers modelled risk by 0.101 log-odds because performance is compared with peers facing the same physical intensity.

## Suggested assurance procedures
1. Obtain the calculation behind the Scope 1+2 intensity of 181.9162 tCO2e per Rs crore (K1): emissions boundary, the turnover denominator used, and whether the basis is standalone or consolidated.
2. Request a reconciliation of the prior-year restatement of 3.7227 log points (K6) - what changed, which periods it affects, and whether the comparative was restated consistently across the BRSR and the financial statements.
3. For claims C1 to C8, ask management to provide the quantity, baseline year and target date implied by the wording, or to qualify the statements where no such support exists.
4. Confirm the scope and level of the independent GHG assessment recorded at K9 = 1.0, and why it coexists with BRSR Core being unassured (K8 = 0.0); establish whether intensity as well as absolute emissions falls within that scope.
5. Compare the Principle 6 narrative with the prior year (S6 = 0.993) and obtain evidence that initiatives described as continuing were actually active in the reporting period, including the renewable share reported at 0.0 (K3).

## Evidence: riskiest claims
- `C1` (Governance & policy; quantified=False, hedges=0) — “Our sustainability journey this year has been marked by significant progress, reflecting our commitment to responsible business practices and our participation in the UN Global Compact network, which aligns us with its ten guiding principles for a better tomorrow.”
- `C2` (GHG emissions; quantified=False, hedges=0) — “As part of our sustainability efforts, we have initiated collaborations with select manufacturing partners to recover carbon black from end-of-life tyres.”
- `C3` (GHG emissions; quantified=False, hedges=0) — “The Company, thus, continues to take substantial measures to reduce its GHG emissions across its value chain.”
- `C4` (Governance & policy; quantified=False, hedges=1) — “PCBL actively collaborates with its suppliers and customers to raise awareness about environmental and social issues and encourages the adoption of sustainable practices.”
- `C5` (Governance & policy; quantified=False, hedges=0) — “These initiatives reflect PCBL’s commitment to sustainable operations and responsible environmental stewardship.”

## Limitations
- The GRS is a statistical triage signal ranked within fiscal year and sector; it is not a finding of greenwashing, misstatement or intent, and it does not by itself support any regulatory conclusion.
- Drivers are model attributions (SHAP) for this filing, not causal explanations, and the underlying model achieves moderate discrimination only.
- The claim review covers the eight highest-risk sentences surfaced by the extractor, not the complete report; absence of a quantity in these sentences does not mean the report contains no quantified disclosure elsewhere.
- The reported-versus-recomputed intensity mismatch is 0.0 (K7), which shows the arithmetic is internally consistent; it does not verify the underlying activity data.

_Grounding guard: passed_