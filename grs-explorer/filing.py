"""The company's own BRSR PDF, with the sentences and figures behind the analysis located on its pages.

The pipeline reads the XBRL filing; the PDF is a separate rendering of the same disclosure. Everything
here is found by matching XBRL text and numbers against the PDF's text layer, so anything that cannot be
matched is reported as such rather than guessed.
"""
import io
import json
import logging
import re
import threading
from functools import lru_cache
from urllib.parse import urlparse

import pandas as pd
import pypdfium2 as pdfium
import requests

from common import FY_ORDER, INTERIM, ROOT

import analytics

PDF_DIR = ROOT / "data" / "raw" / "pdf"
ALLOWED_HOSTS = {"nsearchives.nseindia.com", "archives.nseindia.com"}
MAX_BYTES = 80 * 1024 * 1024
_PDFIUM = threading.RLock()  # PDFium is not thread-safe


log = logging.getLogger(__name__)


class FilingUnavailable(Exception):
    pass


# ---------------------------------------------------------------- fetching
def pdf_url(symbol, fy):
    idx = pd.read_csv(INTERIM / "filing_index.csv")
    r = idx[(idx.symbol == symbol) & (idx.fy == fy)]
    url = None if r.empty else r.iloc[0].pdf_url
    if not isinstance(url, str) or not url.lower().endswith(".pdf"):
        raise FilingUnavailable("NSE's filing index has no PDF for this filing.")
    return url


def pdf_path(symbol, fy):
    """Local copy of the filing PDF, downloaded from NSE on first use."""
    url = pdf_url(symbol, fy)
    path = PDF_DIR / f"{symbol}_{fy}.pdf"
    if path.exists():
        return path
    if urlparse(url).scheme != "https" or urlparse(url).hostname not in ALLOWED_HOSTS:
        raise FilingUnavailable("The filing's PDF link does not point to NSE.")
    try:
        with requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=60, stream=True) as r:
            r.raise_for_status()
            data = bytearray()
            for chunk in r.iter_content(1 << 16):
                data += chunk
                if len(data) > MAX_BYTES:
                    raise FilingUnavailable("The PDF is too large to load.")
    except requests.RequestException as e:
        status = getattr(e.response, "status_code", None)
        log.warning("PDF download failed: %s status=%s url=%s", type(e).__name__, status, url)
        raise FilingUnavailable(f"Could not download the PDF from NSE ({type(e).__name__}).") from e
    if not data.startswith(b"%PDF"):
        raise FilingUnavailable("NSE did not return a PDF for this link.")
    PDF_DIR.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{threading.get_ident()}.part")
    tmp.write_bytes(data)
    tmp.replace(path)
    return path


# ---------------------------------------------------------------- reading the text layer
NUMBER = re.compile(r"(?<![\w.,])\d[\d,]*(?:\.\d+)?(?![\w]|[.,]\d)")


@lru_cache(maxsize=8)
def _read(path):
    """Per page: size, raw text and one box (or None) per character, in top-left page fractions."""
    pages = []
    with _PDFIUM:
        doc = pdfium.PdfDocument(path)
        try:
            for page in doc:
                x0, y0, x1, y1 = page.get_bbox()
                w, h, rot = (x1 - x0) or 1, (y1 - y0) or 1, page.get_rotation()
                tp = page.get_textpage()
                chars, boxes = [], []
                for i in range(tp.count_chars()):
                    c = tp.get_text_range(i, 1) or " "
                    chars.append(c[0])
                    if c[0].isspace():
                        boxes.append(None)
                        continue
                    left, bottom, right, top = tp.get_charbox(i, loose=True)
                    u0, u1 = (left - x0) / w, (right - x0) / w
                    v0, v1 = (y1 - top) / h, (y1 - bottom) / h
                    if rot == 90:
                        u0, v0, u1, v1 = 1 - v1, u0, 1 - v0, u1
                    elif rot == 180:
                        u0, v0, u1, v1 = 1 - u1, 1 - v1, 1 - u0, 1 - v0
                    elif rot == 270:
                        u0, v0, u1, v1 = v0, 1 - u1, v1, 1 - u0
                    boxes.append((u0, v0, u1, v1))
                pw, ph = page.get_size()
                pages.append({"w": pw, "h": ph, "text": "".join(chars), "boxes": boxes})
        finally:
            doc.close()
    return pages


def _norm(s):
    return "".join(c for c in s.lower() if c.isalnum())


def _line_rects(boxes):
    """Merge character boxes into one rectangle per line of text (including text printed sideways)."""
    rects = []
    for b in boxes:
        if b is None:
            continue
        r = rects[-1] if rects else None
        mid = (b[1] + b[3]) / 2
        if r and r[1] <= mid <= r[3] and -0.02 <= b[0] - r[2] <= 0.04 and r[3] - r[1] <= 2 * (b[3] - b[1]):
            rects[-1] = [min(r[0], b[0]), min(r[1], b[1]), max(r[2], b[2]), max(r[3], b[3])]
        elif (r and r[0] <= (b[0] + b[2]) / 2 <= r[2] and max(b[1] - r[3], r[1] - b[3]) <= 0.02
              and abs((b[0] + b[2]) - (r[0] + r[2])) / 2 < (b[2] - b[0]) / 2):  # sideways: same column, adjacent
            rects[-1] = [min(r[0], b[0]), min(r[1], b[1]), max(r[2], b[2]), max(r[3], b[3])]
        else:
            rects.append(list(b))
    return [[round(float(v), 5) for v in r] for r in rects]


def _text_index(pages):
    """The whole document as one normalised string, with a (page, char) back-reference per letter."""
    out, back = [], []
    for p, page in enumerate(pages):
        for i, c in enumerate(page["text"]):
            if c.isalnum():
                for low in c.lower():
                    out.append(low)
                    back.append((p, i))
    return "".join(out), back


def locate_sentence(pages, index, sentence):
    """[{page, rects}] for the first occurrence of the sentence, or [] when the PDF does not contain it."""
    full, back = index
    needle = _norm(sentence)
    if len(needle) < 12:
        return []
    at = full.find(needle)
    if at < 0:
        return []
    by_page = {}
    for p, i in back[at:at + len(needle)]:
        lo, hi = by_page.get(p, (i, i))
        by_page[p] = (min(lo, i), max(hi, i))
    return [{"page": p, "rects": _line_rects(pages[p]["boxes"][lo:hi + 1])} for p, (lo, hi) in by_page.items()]


def _numbers(pages):
    found = []
    for p, page in enumerate(pages):
        for m in NUMBER.finditer(page["text"]):
            raw = m.group().rstrip(",")
            rects = _line_rects(page["boxes"][m.start():m.start() + len(raw)])
            if not rects:
                continue
            digits = raw.replace(",", "")
            decimals = len(digits.split(".")[1]) if "." in digits else 0
            found.append({"page": p, "value": float(digits), "decimals": decimals, "rects": rects})
    return found


def _same(token, value):
    """The printed number equals the XBRL value at the precision it is printed with."""
    if abs(token["value"] - value) > 0.5 * 10 ** -token["decimals"] + abs(value) * 1e-9:
        return False
    return abs(token["value"] - value) <= abs(value) * 0.005  # a rounded "2" must not match 1.7859


def locate_figure(numbers, cy, py):
    """Where this year's figure is printed.

    A table row prints this year and last year side by side, so a match on both is trusted. A lone value
    is accepted only when it is printed exactly once and is distinctive enough not to be a coincidence.
    """
    hits = [t for t in numbers if _same(t, cy)]
    if py is not None and py != 0:
        previous = [t for t in numbers if _same(t, py)]
        for t in hits:
            a = t["rects"][0]
            for u in previous:
                b = u["rects"][0]
                if u["page"] == t["page"] and u is not t and b[0] > a[0] and abs((a[1] + a[3]) - (b[1] + b[3])) / 2 < 0.006:
                    return {"page": t["page"], "rects": t["rects"], "match": "row"}
    distinctive = len(re.sub(r"\D", "", f"{cy:.10g}").strip("0")) >= 4
    if len(hits) == 1 and distinctive:
        return {"page": hits[0]["page"], "rects": hits[0]["rects"], "match": "unique"}
    return None


# ---------------------------------------------------------------- what each highlight means
FIGURES = [  # XBRL element, label, unit, model features it feeds
    ("Turnover", "Turnover", "₹", ["log_turnover"]),
    ("TotalScope1Emissions", "Scope 1 emissions", "tCO2e", []),
    ("TotalScope2Emissions", "Scope 2 emissions", "tCO2e", []),
    ("TotalScope3Emissions", "Scope 3 emissions", "tCO2e", ["scope3_disclosed"]),
    ("TotalScope1AndScope2EmissionsIntensityPerRupeeOfTurnover", "Scope 1+2 intensity (as reported)", "", ["intensity_mismatch"]),
    ("TotalEnergyConsumedFromRenewableAndNonRenewableSources", "Total energy consumed", "GJ", []),
    ("TotalEnergyConsumedFromRenewableSources", "Renewable energy consumed", "GJ", []),
    ("EnergyIntensityPerRupeeOfTurnover", "Energy intensity (as reported)", "", []),
    ("TotalVolumeOfWaterWithdrawal", "Water withdrawn", "kL", []),
    ("TotalVolumeOfWaterConsumption", "Water consumed", "kL", []),
    ("WaterIntensityPerRupeeOfTurnover", "Water intensity (as reported)", "", []),
    ("TotalWasteGenerated", "Waste generated", "t", []),
    ("TotalWasteRecovered", "Waste recovered", "t", []),
]


def _claim_features(row, carried, boiler):
    feats = ["specificity_index", "cb_specificity"]
    if row.hedge > 0:
        feats.append("hedge_density")
    if row.puff > 0:
        feats.append("puffery_density")
    if carried:
        feats.append("verbatim_carryover")
    if boiler:
        feats.append("boilerplate_share")
    return feats


def _drivers(store, symbol, fy, names):
    """SHAP contribution of each named feature. These describe the whole filing, not one highlight."""
    shap = analytics._row(store.shap, symbol, fy)
    return [{"feature": f, "description": store.desc[f], "shap": round(float(shap[f]), 3)}
            for f in names if f in store.features]


def _claims(store, symbol, fy):
    s = store.sent[(store.sent.symbol == symbol) & (store.sent.fy == fy) & (store.sent.claim_yes >= 0.5)]
    fys = sorted(store.grs[store.grs.symbol == symbol].fy, key=FY_ORDER.index)
    prev = fys[fys.index(fy) - 1] if fys.index(fy) > 0 else None
    prev_norms = set(store.sent[(store.sent.symbol == symbol) & (store.sent.fy == prev)].norm) if prev else set()
    checks = store.claims[(store.claims.symbol == symbol) & (store.claims.fy == fy)]
    status = {_norm(r.sentence): r.status for r in checks.itertuples()}
    out = []
    for t in s.drop_duplicates("norm").itertuples():
        carried, boiler = bool(prev and t.norm in prev_norms), bool(t.n_firms >= 6)
        checked = status.get(_norm(t.sentence))
        notes = []
        if checked == "contradicted":
            notes.append("The company's own filed figures do not support this reduction claim.")
        elif checked:
            notes.append(f"Checked against the filed figures: {checked.replace('_', ' ')}.")
        notes.append("Carries a number with a unit or a dated baseline." if t.quant else
                     "No number with a unit or a dated baseline, so it cannot be checked from this sentence.")
        if t.hedge > 0:
            notes.append("Uses hedging words.")
        if t.puff > 0:
            notes.append("Uses promotional words.")
        if t.aspire > 0:
            notes.append("Describes an aim rather than a result.")
        if carried:
            notes.append(f"Repeated word for word from the {prev} filing.")
        if boiler:
            notes.append(f"The same sentence appears in {int(t.n_firms)} companies' filings.")
        kind = ("contradicted" if checked == "contradicted" else
                "weak" if (not t.quant) or t.hedge > 0 or t.puff > 0 else "claim")
        out.append({"kind": kind, "title": f"{t.topic} claim", "text": t.sentence, "notes": notes,
                    "marks": analytics._segments(t.sentence),
                    "drivers": _drivers(store, symbol, fy, _claim_features(t, carried, boiler))})
    return out


def _figures(store, symbol, fy):
    facts = facts_for(symbol, fy)
    a = analytics._row(store.analysis, symbol, fy)
    out = []
    for element, label, unit, feats in FIGURES:
        cy, py = facts.get((element, "CY")), facts.get((element, "PY"))
        if cy is None or cy == 0:
            continue
        notes = []
        if py:
            change = (cy / py - 1) * 100
            notes.append(f"Previous year: {_fmt(py)} {unit}".rstrip() + f" ({change:+.1f}% change).")
        if element.startswith("TotalScope1AndScope2") and not pd.isna(a.intensity_mismatch_flag):
            notes.append("Does not match emissions ÷ turnover: it is off by a power of ten."
                         if a.intensity_mismatch_flag else "Consistent with emissions ÷ turnover.")
        out.append({"kind": "figure", "title": label, "text": f"{_fmt(cy)} {unit}".rstrip(), "notes": notes,
                    "drivers": _drivers(store, symbol, fy, feats), "cy": cy, "py": py})
    return out


def _fmt(v):
    return f"{v:,.0f}" if abs(v) >= 1000 else f"{v:,.4g}"


@lru_cache(maxsize=1)
def _facts_table():
    """Numeric XBRL facts for the figures above; read once, since the full table has 1.8M rows."""
    path = INTERIM / "facts.parquet"
    if not path.exists():
        return None
    t = pd.read_parquet(path, columns=["symbol", "fy", "element", "period", "value"])
    return t[t.element.isin([f[0] for f in FIGURES]) & t.period.isin(["CY", "PY"])]


def facts_for(symbol, fy):
    t = _facts_table()
    if t is None:
        return {}
    out = {}
    for row in t[(t.symbol == symbol) & (t.fy == fy)].itertuples():
        v = pd.to_numeric(row.value, errors="coerce")
        if not pd.isna(v):
            out.setdefault((row.element, row.period), float(v))
    return out


# ---------------------------------------------------------------- public API
def annotate(store, symbol, fy):
    # Highlights computed ahead of time, for hosts too small to read a large PDF's text layer.
    # Delete these files whenever the scores or the PDFs change.
    ready = PDF_DIR / f"{symbol}_{fy}.json"
    if ready.exists():
        return json.loads(ready.read_text())
    path = pdf_path(symbol, fy)
    try:
        pages = _read(str(path))
    except pdfium.PdfiumError as e:
        raise FilingUnavailable("The PDF could not be opened.") from e
    index, numbers = _text_index(pages), _numbers(pages)
    if len(index[0]) < 500:
        raise FilingUnavailable("This PDF is a scanned image with no text layer, so nothing can be located in it.")
    highlights, missing = [], []
    for item in _claims(store, symbol, fy):
        spots = locate_sentence(pages, index, item["text"])
        (highlights if spots else missing).append({**item, "spots": spots})
    for item in _figures(store, symbol, fy):
        cy, py = item.pop("cy"), item.pop("py")
        spot = locate_figure(numbers, cy, py)
        if spot:
            item["notes"].append("Located by matching this year and last year on the same table row."
                                 if spot["match"] == "row" else "Located as the only place this number is printed.")
            highlights.append({**item, "spots": [{"page": spot["page"], "rects": spot["rects"]}]})
        else:
            missing.append({**item, "spots": []})
    highlights.sort(key=lambda h: (h["spots"][0]["page"], h["spots"][0]["rects"][0][1]))
    for n, h in enumerate(highlights + missing):
        h["id"] = n
    return {"symbol": symbol, "fy": fy, "source_url": pdf_url(symbol, fy),
            "pages": [{"w": p["w"], "h": p["h"]} for p in pages],
            "highlights": highlights, "missing": missing,
            "figures_available": _facts_table() is not None}


@lru_cache(maxsize=64)
def _png(path, number, width):
    with _PDFIUM:
        doc = pdfium.PdfDocument(path)
        try:
            if not 0 <= number < len(doc):
                raise IndexError(number)
            page = doc[number]
            image = page.render(scale=width / page.get_size()[0]).to_pil()
        finally:
            doc.close()
    buf = io.BytesIO()
    image.save(buf, format="PNG", optimize=False)
    return buf.getvalue()


def page_png(symbol, fy, number, width=1400):
    return _png(str(pdf_path(symbol, fy)), number, width)
