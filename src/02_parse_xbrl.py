"""Stage 1a — Parse BRSR XBRL instances into analysis-ready tables.

For every filing we keep:
  * all non-dimensional facts, tagged by period (CY = reporting year, PY = prior
    year, PPY = two years prior, as re-reported inside this filing)
  * the principal NIC code (the business activity with the largest turnover share)
  * every narrative ExplanatoryTextBlock / free-text answer (cleaned)

Output:
  data/interim/facts.parquet   long table: symbol, fy, element, period, value
  data/interim/texts.parquet   long table: symbol, fy, element, text
  data/interim/filing_meta.parquet  one row per filing
"""
import gzip
import html
import re
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pandas as pd
from lxml import etree

ROOT = Path(__file__).resolve().parents[1]
XBRL = ROOT / "data" / "raw" / "xbrl"
INTERIM = ROOT / "data" / "interim"
NS_XBRLI = "{http://www.xbrl.org/2003/instance}"
NS_DI = "{http://xbrl.org/2006/xbrldi}"
TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")


def clean_text(s: str) -> str:
    s = html.unescape(html.unescape(s or ""))
    s = TAG_RE.sub(" ", s)
    return WS_RE.sub(" ", s).strip()


def parse(path: Path):
    sym, fy = path.name[:-7].rsplit("_", 1)
    fy_end = int("20" + fy[-2:])
    root = etree.fromstring(gzip.decompress(path.read_bytes()), etree.XMLParser(huge_tree=True, recover=True))

    ctx = {}
    for c in root.iter(NS_XBRLI + "context"):
        end = c.findtext(f"{NS_XBRLI}period/{NS_XBRLI}endDate") or c.findtext(f"{NS_XBRLI}period/{NS_XBRLI}instant")
        dims = {}
        for m in c.iter(NS_DI + "explicitMember", NS_DI + "typedMember"):
            val = m.text if m.tag.endswith("explicitMember") else "".join(m.itertext())
            dims[m.get("dimension").split(":")[-1]] = (val or "").strip()
        lag = fy_end - int(end[:4]) if end else None
        ctx[c.get("id")] = ({0: "CY", 1: "PY", 2: "PPY"}.get(lag, f"L{lag}"), dims)

    facts, texts, nic = [], [], []
    for el in root:
        if not isinstance(el.tag, str) or "in-capmkt" not in el.tag:
            continue
        name = el.tag.split("}")[1]
        cref = el.get("contextRef")
        if cref not in ctx:
            continue
        period, dims = ctx[cref]
        raw = el.text or ""
        if name == "NICCodeOfProductOrServiceSoldByTheEntity" or name == "NICCodeOfBusinessActivity":
            nic.append((cref, raw.strip()))
        if name == "PercentageOfTotalTurnoverForBusinessActivities":
            nic.append((cref, "PCT:" + raw.strip()))
        if dims:
            continue
        if "TextBlock" in name or (len(raw) > 200 and el.get("unitRef") is None):
            t = clean_text(raw)
            if t:
                texts.append((sym, fy, name, period, t))
        else:
            facts.append((sym, fy, name, period, raw.strip()[:500], el.get("unitRef"), el.get("decimals")))

    # principal NIC: the activity context with the largest turnover share
    by_ctx = {}
    for cref, v in nic:
        d = by_ctx.setdefault(cref, {})
        if v.startswith("PCT:"):
            d["pct"] = v[4:]
        else:
            d["nic"] = v
    best, best_pct = None, -1.0
    for d in by_ctx.values():
        if "nic" not in d:
            continue
        try:
            p = float(d.get("pct", 0) or 0)
        except ValueError:
            p = 0.0
        if p > best_pct:
            best, best_pct = d["nic"], p
    meta = {"symbol": sym, "fy": fy, "n_facts": len(facts), "n_texts": len(texts),
            "nic_code": best, "nic_turnover_share": best_pct if best else None}
    return facts, texts, meta


def main():
    files = sorted(XBRL.glob("*.xml.gz"))
    F, T, M = [], [], []
    with ProcessPoolExecutor() as ex:
        for i, (f, t, m) in enumerate(ex.map(parse, files, chunksize=8), 1):
            F += f
            T += t
            M.append(m)
            if i % 500 == 0:
                print(i, "parsed", flush=True)
    pd.DataFrame(F, columns=["symbol", "fy", "element", "period", "value", "unit", "decimals"]).to_parquet(INTERIM / "facts.parquet")
    pd.DataFrame(T, columns=["symbol", "fy", "element", "period", "text"]).to_parquet(INTERIM / "texts.parquet")
    pd.DataFrame(M).to_parquet(INTERIM / "filing_meta.parquet")
    print("facts", len(F), "texts", len(T), "filings", len(M))


if __name__ == "__main__":
    main()
