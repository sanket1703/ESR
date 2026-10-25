"""Score history: one snapshot per distinct pipeline output, so every quarterly re-run is comparable.

On each store load the explorer hashes data/processed/grs_scores.parquet; if no snapshot carries that hash
yet, it writes outputs/grs_history/<timestamp>.parquet (+ .json metadata). Nothing else is needed — re-run
the pipeline, hit Refresh, and the Changes view shows what moved and why.
"""
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from common import FY_ORDER, PROCESSED, ROOT

KEEP = ["symbol", "company", "fy", "sector", "GRS", "GRS_prob", "GRS_band", "DECOUPLED"]
BANDS = ["Low", "Moderate", "High", "Critical"]


def history_dir() -> Path:
    d = Path(os.environ.get("GRS_HISTORY_DIR") or ROOT / "outputs" / "grs_history")
    d.mkdir(parents=True, exist_ok=True)
    return d


def _file_hash(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def list_snapshots():
    out = []
    for meta in sorted(history_dir().glob("*.json")):
        try:
            m = json.loads(meta.read_text())
        except (OSError, ValueError):
            continue
        if (meta.with_suffix(".parquet")).exists():
            out.append(m)
    return sorted(out, key=lambda m: m["created"])


def ensure_snapshot(store, label=None):
    """Write a snapshot of the current scores unless one with the same content hash exists. Returns its id."""
    src = PROCESSED / "grs_scores.parquet"
    digest = _file_hash(src)
    for m in list_snapshots():
        if m["hash"] == digest:
            return m["id"]
    now = datetime.now(timezone.utc)
    sid = now.strftime("%Y%m%d-%H%M%S")
    d = history_dir()
    store.grs[KEEP].assign(GRS_band=store.grs.GRS_band.astype(str)).to_parquet(d / f"{sid}.parquet")
    models = store.metrics.get("models", {})
    auc = models.get("XGBoost — GRS", {}).get("auc")
    meta = {"id": sid, "created": now.isoformat(timespec="seconds"), "hash": digest,
            "label": label or f"Pipeline output of {datetime.fromtimestamp(src.stat().st_mtime).strftime('%d %b %Y %H:%M')}",
            "filings": int(len(store.grs)), "companies": int(store.grs.symbol.nunique()),
            "fys": sorted(store.grs.fy.unique().tolist(), key=FY_ORDER.index), "model_auc": auc}
    (d / f"{sid}.json").write_text(json.dumps(meta, indent=2))
    return sid


def load_snapshot(sid):
    if not sid or "/" in sid or "\\" in sid or ".." in sid:
        raise KeyError(f"Unknown snapshot '{sid}'")
    p = history_dir() / f"{sid}.parquet"
    if not p.exists():
        raise KeyError(f"Unknown snapshot '{sid}'")
    return pd.read_parquet(p)


def _num(v, nd=1):
    return None if v is None or (isinstance(v, float) and not np.isfinite(v)) or pd.isna(v) else round(float(v), nd)


def drift(from_id=None, to_id=None, limit=25):
    """Compare two snapshots (default: the two most recent)."""
    snaps = list_snapshots()
    if len(snaps) < 2 and not (from_id and to_id):
        return {"snapshots": snaps, "from": snaps[0] if snaps else None, "to": None, "ready": False}
    ids = [s["id"] for s in snaps]
    to_id = to_id or ids[-1]
    from_id = from_id or (ids[ids.index(to_id) - 1] if to_id in ids and ids.index(to_id) > 0 else ids[0])
    if from_id == to_id:
        raise ValueError("Pick two different snapshots")
    a, b = load_snapshot(from_id), load_snapshot(to_id)
    m = a.merge(b, on=["symbol", "fy"], how="outer", suffixes=("_a", "_b"), indicator=True)
    both = m[m._merge == "both"].copy()
    both["delta"] = both.GRS_b - both.GRS_a
    both["company"] = both.company_b.fillna(both.company_a)
    both["sector"] = both.sector_b.fillna(both.sector_a)

    transitions = {fa: {fb: int(((both.GRS_band_a == fa) & (both.GRS_band_b == fb)).sum()) for fb in BANDS} for fa in BANDS}
    hist_edges = [-100, -30, -20, -10, -5, -1, 1, 5, 10, 20, 30, 100.01]
    counts, _ = np.histogram(both.delta.dropna(), bins=hist_edges)
    labels = ["≤ −30", "−30…−20", "−20…−10", "−10…−5", "−5…−1", "±1", "1…5", "5…10", "10…20", "20…30", "≥ 30"]

    def row(r):
        return {"symbol": r.symbol, "company": r.company, "sector": r.sector, "fy": r.fy, "from": _num(r.GRS_a),
                "to": _num(r.GRS_b), "delta": _num(r.delta), "band_from": r.GRS_band_a, "band_to": r.GRS_band_b}

    movers = both.reindex(both.delta.abs().sort_values(ascending=False).index).head(limit)
    added = m[m._merge == "right_only"]
    removed = m[m._merge == "left_only"]
    by_sector = (both.groupby("sector").agg(n=("delta", "size"), mean_delta=("delta", "mean"),
                                            mean_abs=("delta", lambda s: s.abs().mean()))
                 .reset_index().sort_values("mean_abs", ascending=False))
    meta = {s["id"]: s for s in snaps}
    return {
        "ready": True, "snapshots": snaps, "from": meta.get(from_id, {"id": from_id}), "to": meta.get(to_id, {"id": to_id}),
        "summary": {"compared": int(len(both)), "added": int(len(added)), "removed": int(len(removed)),
                    "changed_5": int((both.delta.abs() >= 5).sum()), "changed_1": int((both.delta.abs() >= 1).sum()),
                    "mean_abs_delta": _num(both.delta.abs().mean(), 2),
                    "band_changes": int((both.GRS_band_a != both.GRS_band_b).sum()),
                    "into_high": int((~both.GRS_band_a.isin(["High", "Critical"]) & both.GRS_band_b.isin(["High", "Critical"])).sum()),
                    "out_of_high": int((both.GRS_band_a.isin(["High", "Critical"]) & ~both.GRS_band_b.isin(["High", "Critical"])).sum()),
                    "rank_correlation": _num(both.GRS_a.corr(both.GRS_b, method="spearman"), 4)},
        "transitions": transitions, "bands": BANDS,
        "histogram": [{"label": l, "count": int(c)} for l, c in zip(labels, counts)],
        "movers": [row(r) for r in movers.itertuples()],
        "added": [{"symbol": r.symbol, "company": r.company_b, "fy": r.fy, "GRS": _num(r.GRS_b), "band": r.GRS_band_b}
                  for r in added.head(limit).itertuples()],
        "removed": [{"symbol": r.symbol, "company": r.company_a, "fy": r.fy, "GRS": _num(r.GRS_a), "band": r.GRS_band_a}
                    for r in removed.head(limit).itertuples()],
        "by_sector": [{"sector": r.sector, "n": int(r.n), "mean_delta": _num(r.mean_delta, 2), "mean_abs": _num(r.mean_abs, 2)}
                      for r in by_sector.itertuples()],
    }


def company_drift(symbol):
    """This company's score per filing in each snapshot, oldest first (for the company report)."""
    rows = []
    for s in list_snapshots():
        df = load_snapshot(s["id"])
        for r in df[df.symbol == symbol].itertuples():
            rows.append({"snapshot": s["id"], "label": s["label"], "created": s["created"], "fy": r.fy,
                         "GRS": _num(r.GRS), "band": r.GRS_band})
    return rows
