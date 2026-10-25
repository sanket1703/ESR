"""Run a Claude-authored memo through the same guard, renderer and audit trail as the pipeline.

The unattended path (`09_agentic_pipeline.py --mode llm`) needs API credentials. This helper covers the
in-session case: the Extractor/Explainer roles are performed by Claude Opus 5 inside a Claude Code session,
the output is handed back as JSON, and it is then subjected to the *identical* deterministic checks —
grounding guard, evidence-ID validation, determination-language ban — before being written out.

Usage:  python src/09b_llm_memo.py <symbol> <fy> <memo.json> [<claim_tags.json>]
Writes: outputs/memos/<symbol>_<fy>_llm.{md,json}
"""
import datetime as dt
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import importlib

pipe = importlib.import_module("09_agentic_pipeline")

MODE = "llm (Claude Opus 5, in-session; not the unattended API path)"


def main():
    sym, fy, memo_path = sys.argv[1], sys.argv[2], sys.argv[3]
    tags_path = sys.argv[4] if len(sys.argv) > 4 else None
    store = pipe.EvidenceStore()
    claims = store.claim_sentences(sym, fy)
    pack = {"score": store.score(sym, fy), "kpis": store.kpis(sym, fy), "claims": claims,
            "verifications": store.verify(sym, fy)}
    pack["claim_tags"] = json.load(open(tags_path)) if tags_path else pipe.ExtractorAgent("offline").run(claims)

    memo = json.load(open(memo_path))
    issues = pipe.grounding_guard(memo, pack)
    used = MODE
    if issues:  # same policy as the pipeline: a failing memo is replaced by the deterministic template
        memo, used = pipe.template_memo(pack), "offline (guard fallback)"
    trail = {"timestamp": dt.datetime.now().isoformat(timespec="seconds"), "mode_requested": "llm", "mode_used": used,
             "llm_model": "claude-opus-5", "score_model": "models/grs_xgb.json",
             "score_model_sha256": hashlib.sha256(Path("models/grs_xgb.json").read_bytes()).hexdigest()[:16],
             "evidence_sha256": hashlib.sha256(json.dumps(pack, sort_keys=True, default=str).encode()).hexdigest()[:16],
             "guard_issues_initial": issues, "guard_issues_final": pipe.grounding_guard(memo, pack),
             "evidence": pack, "memo": memo}
    base = pipe.OUT / f"{sym}_{fy}_llm"
    json.dump(trail, open(f"{base}.json", "w"), indent=2, default=str)
    open(f"{base}.md", "w").write(pipe.render_md(memo, pack, trail))
    print(f"{sym} {fy}: guard_initial={issues or 'ok'} | mode_used={used}")
    print(f"written: {base}.md")


if __name__ == "__main__":
    main()
