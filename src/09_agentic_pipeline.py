"""Stage 4 — Agentic triage pipeline: deterministic core, constrained LLM roles.

    ┌────────────┐   ┌─────────────┐   ┌───────────┐   ┌─────────────┐   ┌───────────┐
    │ Extractor  │──▶│  Verifier   │──▶│  Scorer   │──▶│  Explainer  │──▶│ Grounding │──▶ auditor memo
    │ (LLM, JSON │   │ (tools, no  │   │ (XGBoost  │   │ (LLM agent, │   │  guard    │    + audit trail
    │  schema)   │   │  LLM)       │   │  + SHAP)  │   │  tool use)  │   │ (rules)   │
    └────────────┘   └─────────────┘   └───────────┘   └─────────────┘   └───────────┘

Design rules (from SEBI's 2025 AI/ML consultation: explainability, accountability, auditability):
  1. The LLM never produces the score. The GRS comes from the monotone XGBoost model.
  2. The Extractor may only fill a fixed JSON schema (BRSR Core attribute, NGRBC
     principle, claim type, quantified/baseline/deadline flags).
  3. The Explainer can only read evidence through read-only tools and must cite
     evidence IDs; it is forbidden from making determinations ("is greenwashing").
  4. A rule-based Grounding Guard rejects any memo that contains a number not present
     in the evidence pack, cites an unknown evidence ID, or uses determination language.
     Rejected memos fall back to a deterministic template.
  5. Every run writes a hash-stamped audit trail.

Modes: --mode offline (deterministic, no API) | llm (Claude) | auto (llm if credentials resolve).

Usage:
  python src/09_agentic_pipeline.py --top 5 --fy FY2025-26
  python src/09_agentic_pipeline.py --symbol TATASTEEL --fy FY2024-25 --mode llm
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
from typing import List, Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field

sys.path.insert(0, os.path.dirname(__file__))
from common import INTERIM, PROCESSED, ROOT  # noqa: E402

MODEL = "claude-opus-5"
OUT = ROOT / "outputs" / "memos"
OUT.mkdir(parents=True, exist_ok=True)
BRSR_CORE = ["GHG footprint", "Water footprint", "Energy footprint", "Circularity / waste", "Employee wellbeing & safety",
             "Gender diversity", "Inclusive development", "Fairness with customers & suppliers", "Openness of business"]
PRINCIPLES = [f"P{i}" for i in range(1, 10)]
BANNED = re.compile(r"\b(?:is|are|was|were|engag\w+ in|guilty of|committed)\s+(?:greenwash\w*|fraud\w*)|\bfraudulent\b|\bdeliberately mislead", re.I)


# =============================================================== evidence store (read-only tools)
class EvidenceStore:
    def __init__(self):
        self.grs = pd.read_parquet(PROCESSED / "grs_scores.parquet")
        self.shap = pd.read_parquet(PROCESSED / "shap_values.parquet")
        self.kpi = pd.read_parquet(PROCESSED / "kpi_panel.parquet")
        self.claims = pd.read_parquet(PROCESSED / "claim_checks.parquet")
        self.sent = pd.read_parquet(INTERIM / "sentences.parquet",
                                    columns=["symbol", "fy", "element", "sentence", "claim_yes", "quant", "hedge", "aspire",
                                             "puff", "has_year", "baseline", "topic", "vague_lex", "specific_lex"])
        self.desc = pd.read_csv(PROCESSED / "feature_dictionary.csv", index_col=0).description.to_dict()
        self.features = list(self.desc)

    def _row(self, df, sym, fy):
        r = df[(df.symbol == sym) & (df.fy == fy)]
        if r.empty:
            raise KeyError(f"No record for {sym} {fy}")
        return r.iloc[0]

    def score(self, sym, fy):
        g = self._row(self.grs, sym, fy)
        s = self._row(self.shap, sym, fy)[self.features].astype(float)
        peers = self.grs[(self.grs.fy == fy) & (self.grs.sector == g.sector)]
        drivers = []
        for i, f in enumerate(s.abs().sort_values(ascending=False).index[:6], 1):
            v = g[f]
            pct = None if pd.isna(v) else round(float((peers[f] < v).mean() * 100))
            drivers.append({"id": f"S{i}", "feature": f, "description": self.desc[f],
                            "value": None if pd.isna(v) else round(float(v), 3),
                            "sector_percentile": pct, "shap": round(float(s[f]), 3),
                            "direction": "raises risk" if s[f] > 0 else "lowers risk"})
        mitigants = []  # strongest risk-lowering features across ALL features, not only the top-6 by |SHAP|
        for i, f in enumerate(s.sort_values().index[:2], 1):
            if s[f] >= 0:
                break
            v = g[f]
            mitigants.append({"id": f"M{i}", "feature": f, "description": self.desc[f],
                              "value": None if pd.isna(v) else round(float(v), 3),
                              "sector_percentile": None if pd.isna(v) else round(float((peers[f] < v).mean() * 100)),
                              "shap": round(float(s[f]), 3), "direction": "lowers risk"})
        return {"symbol": sym, "company": g.company, "fy": fy, "sector": g.sector, "GRS": float(g.GRS),
                "band": str(g.GRS_band), "probability": round(float(g.GRS_prob), 3), "drivers": drivers,
                "mitigants": mitigants}

    def kpis(self, sym, fy):
        k = self._row(self.kpi, sym, fy)
        peers = self.kpi[(self.kpi.fy == fy) & (self.kpi.sector == k.sector)]
        out = []
        spec = [("int_s12", "Scope 1+2 intensity (tCO2e per ₹ crore)"), ("dlog_int_s12", "YoY change in intensity (log points)"),
                ("renew_share", "Renewable share of energy"), ("waste_recovery", "Waste recovery rate"),
                ("kpi_completeness", "Core KPI completeness"), ("restatement_max", "Largest prior-year restatement (log)"),
                ("intensity_mismatch", "Reported vs recomputed intensity mismatch (log10)"),
                ("core_assured", "BRSR Core assured (1 = yes)"), ("ghg_indep_assessed", "GHG independently assessed (1 = yes)")]
        for i, (c, lab) in enumerate(spec, 1):
            v = k.get(c)
            if pd.isna(v):
                continue
            med = peers[c].median()
            out.append({"id": f"K{i}", "metric": lab, "value": round(float(v), 4),
                        "sector_median": None if pd.isna(med) else round(float(med), 4)})
        return out

    def claim_sentences(self, sym, fy, k=8):
        s = self.sent[(self.sent.symbol == sym) & (self.sent.fy == fy) & (self.sent.claim_yes >= 0.5)].copy()
        s["risk_order"] = s.vague_lex.astype(int) * 2 - s.specific_lex.astype(int)
        s = s.sort_values("risk_order", ascending=False).head(k)
        return [{"id": f"C{i}", "text": t.sentence[:400], "field": t.element[:80], "topic": t.topic,
                 "quantified": bool(t.quant), "has_year": bool(t.has_year), "baseline": bool(t.baseline),
                 "hedges": int(t.hedge), "aspirational": int(t.aspire), "puffery": int(t.puff)}
                for i, t in enumerate(s.itertuples(), 1)]

    def verify(self, sym, fy):
        c = self.claims[(self.claims.symbol == sym) & (self.claims.fy == fy) & (self.claims.status != "not checkable")]
        return [{"id": f"V{i}", "claim": t.sentence[:300], "topic": t.topic_num, "claimed_reduction_pct": float(t.claimed_pct),
                 "actual_change_pct": None if pd.isna(t.actual_dlog_abs) else round(float((np.exp(t.actual_dlog_abs) - 1) * 100), 1),
                 "status": t.status} for i, t in enumerate(c.itertuples(), 1)]


# =============================================================== schemas (constrain every LLM output)
class ClaimTag(BaseModel):
    claim_id: str
    brsr_core_attribute: Literal[tuple(BRSR_CORE + ["Not a BRSR Core attribute"])]
    ngrbc_principle: Literal[tuple(PRINCIPLES)]
    claim_type: Literal["target", "achievement", "initiative", "policy", "aspiration"]
    quantified: bool
    has_baseline: bool
    has_deadline: bool


class ClaimTags(BaseModel):
    tags: List[ClaimTag]


class Driver(BaseModel):
    driver: str = Field(description="Short name of the risk driver")
    evidence_ids: List[str] = Field(description="IDs from the evidence pack, e.g. S1, K3, C2, V1")
    explanation: str = Field(description="One or two sentences, only numbers that appear in the cited evidence")


class AuditorMemo(BaseModel):
    headline: str
    key_drivers: List[Driver]
    mitigating_factors: List[Driver]
    suggested_procedures: List[str] = Field(description="Concrete assurance procedures an auditor could perform")
    limitations: List[str]


# =============================================================== agents
def llm_client():
    import anthropic
    return anthropic.Anthropic()


def credentials_available():
    return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN") or os.environ.get("ANTHROPIC_PROFILE"))


class ExtractorAgent:
    """Constrained extraction: map each claim to BRSR Core attribute / NGRBC principle / claim type."""
    SYSTEM = ("You tag sentences from Indian BRSR sustainability reports. For each claim, fill the schema exactly. "
              "Principle 6 (P6) covers the environment. Mark 'quantified' only if the sentence itself contains a number "
              "with a unit; 'has_baseline' only if it names a comparison year or base value; 'has_deadline' only if it "
              "names a target year. Do not judge whether the claim is true.")

    def __init__(self, mode):
        self.mode = mode

    def run(self, claims):
        if self.mode == "llm" and claims:
            c = llm_client()
            resp = c.beta.messages.parse(
                model=MODEL, max_tokens=4000, system=self.SYSTEM, output_format=ClaimTags,
                betas=["server-side-fallback-2026-07-01"], fallbacks="default",
                messages=[{"role": "user", "content": json.dumps([{"claim_id": x["id"], "text": x["text"]} for x in claims])}])
            if resp.stop_reason != "refusal" and resp.parsed_output:
                return [t.model_dump() for t in resp.parsed_output.tags]
        topic_map = {"GHG emissions": "GHG footprint", "Energy": "Energy footprint", "Water": "Water footprint",
                     "Waste & circularity": "Circularity / waste"}
        out = []
        for x in claims:
            t = x["text"].lower()
            ctype = ("target" if re.search(r"\btarget|by 20[2-7]\d|net[- ]zero", t) else
                     "achievement" if re.search(r"reduc|achiev|saved|installed|recycled|increased", t) else
                     "aspiration" if x["aspirational"] else "policy" if "policy" in t else "initiative")
            out.append({"claim_id": x["id"], "brsr_core_attribute": topic_map.get(x["topic"], "Not a BRSR Core attribute"),
                        "ngrbc_principle": "P6", "claim_type": ctype, "quantified": x["quantified"],
                        "has_baseline": x["baseline"], "has_deadline": bool(re.search(r"by (?:FY\s?)?20[2-7]\d", x["text"]))})
        return out


class ExplainerAgent:
    """Agentic explainer: investigates via read-only tools, then writes a schema-bound, citation-bound memo."""
    SYSTEM = ("You support an assurance professional reviewing a BRSR filing. A statistical model has already produced a "
              "Greenwashing Risk Score (GRS); you do not change it. Use the tools to inspect the evidence behind the top "
              "drivers, then write a triage memo. Rules: cite evidence IDs for every statement; use only numbers that "
              "appear in tool outputs; describe risk indicators, never conclude that the company is greenwashing or "
              "misleading; recommend concrete assurance procedures; state limitations of the score.")

    def __init__(self, mode, store):
        self.mode, self.store = mode, store

    def run(self, pack):
        if self.mode != "llm":
            return template_memo(pack)
        from anthropic import beta_tool
        sym, fy = pack["score"]["symbol"], pack["score"]["fy"]
        store = self.store

        @beta_tool
        def get_score_drivers() -> str:
            """Return the GRS, band and top SHAP drivers (IDs S1..S6) for the filing under review."""
            return json.dumps(pack["score"])

        @beta_tool
        def get_kpis() -> str:
            """Return the filing's environmental KPIs with sector medians (IDs K1..)."""
            return json.dumps(pack["kpis"])

        @beta_tool
        def get_claims() -> str:
            """Return the riskiest environmental claim sentences with lexical flags and schema tags (IDs C1..)."""
            return json.dumps({"claims": pack["claims"], "tags": pack["claim_tags"]})

        @beta_tool
        def get_claim_verifications() -> str:
            """Return numeric reduction claims checked against the filing's own XBRL data (IDs V1..)."""
            return json.dumps(pack["verifications"])

        c = llm_client()
        runner = c.beta.messages.tool_runner(
            model=MODEL, max_tokens=16000, system=self.SYSTEM,
            tools=[get_score_drivers, get_kpis, get_claims, get_claim_verifications],
            messages=[{"role": "user", "content": f"Investigate {pack['score']['company']} ({sym}), {fy}. "
                                                  "Call the tools you need, then summarise your findings."}])
        notes = ""
        for message in runner:
            notes = "".join(b.text for b in message.content if b.type == "text") or notes
        resp = c.beta.messages.parse(
            model=MODEL, max_tokens=8000, system=self.SYSTEM, output_format=AuditorMemo,
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            messages=[{"role": "user", "content": "Evidence pack:\n" + json.dumps(pack, default=str) +
                       "\n\nInvestigation notes:\n" + notes + "\n\nWrite the memo."}])
        if resp.stop_reason == "refusal" or resp.parsed_output is None:
            return template_memo(pack)
        return resp.parsed_output.model_dump()


def warranted(d):
    """A procedure is suggested only when the evidence itself supports it, not merely because the
    feature carries risk in the model (e.g. a 0.0 intensity mismatch needs no recomputation)."""
    v, pct = d["value"], d["sector_percentile"]
    if v is None:
        return False
    rules = {"intensity_mismatch": v > np.log10(1.25), "restatement_max": v > np.log(1.10),
             "specificity_index": pct is not None and pct < 50, "vagueness_ratio": pct is not None and pct > 50,
             "boilerplate_share": v > 0, "kpi_completeness": v < 1, "claim_contradiction_rate": v > 0,
             "core_assured": v == 0}
    return rules.get(d["feature"], True)


def template_memo(pack):
    s = pack["score"]
    up = [d for d in s["drivers"] if d["shap"] > 0][:4]
    down = [d for d in s["drivers"] if d["shap"] < 0]
    down += [m for m in s.get("mitigants", []) if m["feature"] not in {d["feature"] for d in down}]
    down = down[:2]
    def expl(d):
        pct = f", {d['sector_percentile']}th percentile in sector" if d["sector_percentile"] is not None else ""
        return f"{d['description']} = {d['value']}{pct} (SHAP {d['shap']:+.3f})."
    contradicted = [v for v in pack["verifications"] if v["status"] == "contradicted"]
    procs = {"vagueness_ratio": "Request quantified support (baseline, unit, period) for the hedged environmental claims listed.",
             "specificity_index": "Match each environmental claim to a BRSR Core KPI and confirm the underlying calculation.",
             "restatement_max": "Obtain a reconciliation of restated prior-year KPIs and the reason for each restatement.",
             "intensity_mismatch": "Recompute emission intensity from Scope 1+2 and turnover; reconcile to the reported figure.",
             "boilerplate_share": "Ask management for entity-specific evidence behind generic narrative text.",
             "core_assured": "Confirm scope and level (limited vs reasonable) of any BRSR Core assurance.",
             "kpi_completeness": "Enquire why core environmental KPIs are blank or zero.",
             "claim_contradiction_rate": "Investigate claims whose stated reduction conflicts with the tagged XBRL data."}
    return {
        "headline": f"{s['company']} ({s['fy']}): GRS {s['GRS']:.0f}/100 — {s['band']} triage priority within {s['sector']}.",
        "key_drivers": [{"driver": d["feature"], "evidence_ids": [d["id"]], "explanation": expl(d)} for d in up]
        + [{"driver": "Numeric claim contradicted by own XBRL data", "evidence_ids": [v["id"]],
            "explanation": f"Claimed {v['claimed_reduction_pct']}% reduction in {v['topic']}; tagged data show {v['actual_change_pct']}% change."}
           for v in contradicted[:2]],
        "mitigating_factors": [{"driver": d["feature"], "evidence_ids": [d["id"]], "explanation": expl(d)} for d in down],
        "suggested_procedures": [procs[d["feature"]] for d in up if d["feature"] in procs and warranted(d)][:4]
        or ["Perform standard BRSR Core assurance procedures on Principle 6 disclosures."],
        "limitations": ["The GRS is a statistical triage signal, not a finding of greenwashing or intent.",
                        "Labels are derived from sector-relative talk–performance gaps, not from adjudicated cases.",
                        "Scores rank filings within a fiscal year; they are not comparable as absolute probabilities across years."],
    }


def grounding_guard(memo, pack):
    """Reject memos with numbers absent from evidence, unknown evidence IDs, or determination language."""
    fy_re = re.compile(r"(?:FY\s?)?20\d\d-\d\d")  # fiscal-year labels are identifiers, not quantities
    ev_text = json.dumps(pack, default=str)
    ev_nums = {abs(float(x)) for x in re.findall(r"-?\d+(?:\.\d+)?", fy_re.sub(" ", ev_text))}
    ids = set(re.findall(r'"id": "([A-Z]\d+)"', ev_text))
    issues = []
    text = fy_re.sub(" ", json.dumps(memo))
    for n in re.findall(r"(?<![A-Z\w])-?\d+(?:\.\d+)?", text.replace(",", "")):
        v = abs(float(n))
        # tolerance covers rounding to 2 decimal places (e.g. evidence 0.949 written as "0.95"),
        # not rewording a value: 0.051 previously let a wrong 0.15 pass for a true 0.141
        if v in ev_nums or any(abs(v - e) <= max(0.006, abs(e) * 0.003) for e in ev_nums) or v in range(0, 11):
            continue
        issues.append(f"ungrounded number {n}")
    for d in memo.get("key_drivers", []) + memo.get("mitigating_factors", []):
        for i in d["evidence_ids"]:
            if i not in ids:
                issues.append(f"unknown evidence id {i}")
    if BANNED.search(text):
        issues.append("determination language")
    return issues


# =============================================================== orchestrator
def run(store, sym, fy, mode):
    score = store.score(sym, fy)
    claims = store.claim_sentences(sym, fy)
    pack = {"score": score, "kpis": store.kpis(sym, fy), "claims": claims, "verifications": store.verify(sym, fy)}
    pack["claim_tags"] = ExtractorAgent(mode).run(claims)
    memo = ExplainerAgent(mode, store).run(pack)
    issues = grounding_guard(memo, pack)
    used = mode
    if issues and mode == "llm":
        memo, used = template_memo(pack), "offline (guard fallback)"
        issues_after = grounding_guard(memo, pack)
    else:
        issues_after = issues
    trail = {"timestamp": dt.datetime.now().isoformat(timespec="seconds"), "mode_requested": mode, "mode_used": used,
             "llm_model": MODEL if mode == "llm" else None, "score_model": "models/grs_xgb.json",
             "score_model_sha256": hashlib.sha256((ROOT / "models" / "grs_xgb.json").read_bytes()).hexdigest()[:16],
             "evidence_sha256": hashlib.sha256(json.dumps(pack, sort_keys=True, default=str).encode()).hexdigest()[:16],
             "guard_issues_initial": issues, "guard_issues_final": issues_after, "evidence": pack, "memo": memo}
    base = OUT / f"{sym}_{fy}"
    json.dump(trail, open(f"{base}.json", "w"), indent=2, default=str)
    open(f"{base}.md", "w").write(render_md(memo, pack, trail))
    return trail


def render_md(memo, pack, trail):
    s = pack["score"]
    L = [f"# Triage memo — {s['company']} ({s['symbol']}), {s['fy']}", "",
         f"**GRS {s['GRS']:.0f}/100 · {s['band']}** · sector: {s['sector']} · mode: {trail['mode_used']} · "
         f"evidence hash `{trail['evidence_sha256']}`", "", f"> {memo['headline']}", "", "## Key risk drivers"]
    L += [f"- **{d['driver']}** [{', '.join(d['evidence_ids'])}] — {d['explanation']}" for d in memo["key_drivers"]]
    L += ["", "## Mitigating factors"] + [f"- **{d['driver']}** [{', '.join(d['evidence_ids'])}] — {d['explanation']}" for d in memo["mitigating_factors"]]
    L += ["", "## Suggested assurance procedures"] + [f"{i}. {p}" for i, p in enumerate(memo["suggested_procedures"], 1)]
    L += ["", "## Evidence: riskiest claims"] + [f"- `{c['id']}` ({c['topic']}; quantified={c['quantified']}, hedges={c['hedges']}) — “{c['text']}”" for c in pack["claims"][:5]]
    if pack["verifications"]:
        L += ["", "## Evidence: numeric claim checks"] + [f"- `{v['id']}` {v['status']}: claimed {v['claimed_reduction_pct']}% ↓ {v['topic']}, data {v['actual_change_pct']}%" for v in pack["verifications"][:5]]
    L += ["", "## Limitations"] + [f"- {x}" for x in memo["limitations"]]
    L += ["", f"_Grounding guard: {'passed' if not trail['guard_issues_final'] else trail['guard_issues_final']}_"]
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol")
    ap.add_argument("--fy", default="FY2025-26")
    ap.add_argument("--top", type=int, default=0)
    ap.add_argument("--mode", choices=["auto", "offline", "llm"], default="auto")
    a = ap.parse_args()
    mode = ("llm" if credentials_available() else "offline") if a.mode == "auto" else a.mode
    store = EvidenceStore()
    syms = [a.symbol] if a.symbol else store.grs[store.grs.fy == a.fy].nlargest(a.top or 5, "GRS").symbol.tolist()
    for s in syms:
        t = run(store, s, a.fy, mode)
        print(f"{s} {a.fy}: GRS {t['evidence']['score']['GRS']:.0f} ({t['evidence']['score']['band']}), mode={t['mode_used']}, "
              f"guard={'ok' if not t['guard_issues_final'] else t['guard_issues_final']}")


if __name__ == "__main__":
    main()
