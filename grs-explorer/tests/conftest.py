"""Shared fixtures: one EvidenceStore + one live server for the whole session.

Edge-case companies are picked from the live data rather than hardcoded, so the
suite keeps working after the quarterly pipeline re-run changes the dataset.
"""
import json
import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path

import pandas as pd
import pytest
from playwright.sync_api import Page
from werkzeug.serving import make_server

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Score snapshots go to a throwaway folder, never the real outputs/grs_history.
HISTORY_DIR = Path(tempfile.mkdtemp(prefix="grs-history-test-"))
os.environ["GRS_HISTORY_DIR"] = str(HISTORY_DIR)

import app as app_module  # noqa: E402
import history  # noqa: E402


@pytest.fixture(scope="session")
def store():
    return app_module.get_store()


@pytest.fixture(scope="session")
def client(store):
    app_module.app.config["TESTING"] = True
    return app_module.app.test_client()


@pytest.fixture(scope="session")
def live_server(store):
    server = make_server("127.0.0.1", 0, app_module.app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


@pytest.fixture(scope="session")
def samples(store):
    """Representative symbols for each scenario the UI has to handle."""
    g = store.grs
    latest = g.sort_values("fy", key=lambda c: c.map(app_module.fy_sort_key)).groupby("symbol").tail(1)
    counts = g.groupby("symbol").size()
    multi = counts[counts >= 3].index
    contradicted = store.claims[store.claims.status == "contradicted"][["symbol", "fy"]].merge(latest[["symbol", "fy"]])

    def first(series):
        vals = list(series)
        return vals[0] if vals else None

    return {
        "multi_year": "TATASTEEL" if "TATASTEEL" in multi else first(multi),
        "single_year": first(counts[counts == 1].index),
        "critical": first(latest[latest.GRS_band == "Critical"].symbol),
        "ampersand": "MandM" if "MandM" in set(g.symbol) else first(s for s in g.symbol if "and" in s and s.replace("and", "").isupper()),
        "contradicted": first(contradicted.symbol),
        "hyphenated": first(s for s in g.symbol.unique() if "-" in s),
    }


@pytest.fixture
def ui(page: Page, live_server):
    """A page on the app that fails the test on any uncaught JS error or console error."""
    errors = []
    page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    page.on("console", lambda m: m.type == "error" and errors.append(f"console: {m.text}"))
    page.base = live_server
    page.js_errors = errors
    page.goto(live_server + "/")
    yield page
    assert not [e for e in errors if not getattr(page, "allow_errors", False)], errors


def _band(g):
    return "Critical" if g >= 95 else "High" if g >= 80 else "Moderate" if g >= 50 else "Low"


@pytest.fixture
def second_snapshot(store):
    """A synthetic later release: the 6 highest scores fall 40 points, the 4 lowest rise 85, one filing is
    dropped and one new filing appears. Removed afterwards so other tests see a single baseline snapshot."""
    base_id = history.ensure_snapshot(app_module.get_store())
    df = history.load_snapshot(base_id)
    falling = df.sort_values("GRS", ascending=False).head(6).index
    rising = df.sort_values("GRS").head(4).index
    df.loc[falling, "GRS"] -= 40
    df.loc[rising, "GRS"] += 85
    df["GRS_band"] = df.GRS.map(_band)
    falling_keys = df.loc[falling, ["symbol", "fy"]].values.tolist()
    drop_idx = next(i for i in df.index if i not in set(falling) | set(rising))
    dropped = df.loc[drop_idx, ["symbol", "fy"]].tolist()
    df = df.drop(drop_idx)
    added = df.iloc[[0]].assign(fy="FY2026-27")
    df = pd.concat([df, added], ignore_index=True)
    sid = "29990101-000000"
    df.to_parquet(HISTORY_DIR / f"{sid}.parquet")
    (HISTORY_DIR / f"{sid}.json").write_text(json.dumps({
        "id": sid, "created": "2999-01-01T00:00:00+00:00", "hash": "synthetic", "label": "Synthetic test release",
        "filings": int(len(df)), "companies": int(df.symbol.nunique()), "fys": [], "model_auc": 0.7}))
    yield {"base": base_id, "new": sid, "n_falling": len(falling), "n_rising": len(rising),
           "dropped": dropped, "added": added[["symbol", "fy"]].iloc[0].tolist(), "snapshot": df,
           "falling": falling_keys}
    for ext in ("parquet", "json"):
        (HISTORY_DIR / f"{sid}.{ext}").unlink(missing_ok=True)


def pytest_sessionfinish(session, exitstatus):
    shutil.rmtree(HISTORY_DIR, ignore_errors=True)
