"""Stage 0 — Data acquisition.

Builds the master filing index from NSE's public BRSR API (one call per
submission window) and downloads every XBRL instance, gzip-compressed.

Source: https://www.nseindia.com/api/corporate-bussiness-sustainabilitiy
Output: data/interim/filing_index.csv, data/raw/xbrl/<symbol>_<fy>.xml.gz
"""
import csv
import gzip
import json
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
OUT = RAW / "xbrl"
OUT.mkdir(parents=True, exist_ok=True)
(ROOT / "data" / "interim").mkdir(parents=True, exist_ok=True)
UA = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}

rows = []
for f in sorted(RAW.glob("nse_brsr_index_sub*.json")):
    rows += json.load(open(f))["data"]

# Keep the latest submission per (symbol, fiscal year); revisions supersede originals.
# Malformed FY tags (e.g. fyFrom=fyTo=2025) are normalised to the April-March year ending fyTo.
by_key, n_subs = {}, {}
for r in rows:
    fy = f"FY{r['fyTo'] - 1}-{str(r['fyTo'])[-2:]}"
    key = (r["symbol"], fy)
    n_subs[key] = n_subs.get(key, 0) + 1
    ts = time.strptime(r["submissionDate"], "%d-%b-%Y")
    if key not in by_key or ts > by_key[key][0]:
        by_key[key] = (ts, r)
index = []
for (sym, fy), (_, r) in sorted(by_key.items()):
    n_sub = n_subs[(sym, fy)]
    index.append({
        "symbol": sym, "company": r["companyName"], "fy": fy,
        "submission_date": r["submissionDate"], "revision_date": r["revisionDate"],
        "n_submissions": n_sub, "xbrl_url": r["xbrlFile"], "pdf_url": r["attachmentFile"],
        "file": f"{sym}_{fy}.xml.gz".replace("&", "and"),
    })

with open(ROOT / "data" / "interim" / "filing_index.csv", "w", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=list(index[0]))
    w.writeheader()
    w.writerows(index)
print(f"index rows: {len(index)} (from {len(rows)} raw submissions)")


def fetch(rec):
    dest = OUT / rec["file"]
    if dest.exists() and dest.stat().st_size > 1000:
        return "skip"
    for attempt in range(4):
        try:
            req = urllib.request.Request(rec["xbrl_url"], headers={"User-Agent": "Mozilla/5.0"})
            data = urllib.request.urlopen(req, timeout=90).read()
            if b"xbrl" not in data[:2000]:
                raise ValueError("not xbrl")
            dest.write_bytes(gzip.compress(data))
            return "ok"
        except Exception as e:  # noqa: BLE001
            time.sleep(2 * (attempt + 1))
            err = str(e)
    return f"fail {err}"


stats = {}
with ThreadPoolExecutor(8) as ex:
    futs = {ex.submit(fetch, r): r for r in index}
    for i, fu in enumerate(as_completed(futs), 1):
        s = fu.result().split()[0]
        stats[s] = stats.get(s, 0) + 1
        if s == "fail":
            print("FAIL", futs[fu]["symbol"], futs[fu]["fy"], fu.result())
        if i % 250 == 0:
            print(i, stats, flush=True)
print("done", stats)
