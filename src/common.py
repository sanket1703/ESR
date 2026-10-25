"""Shared configuration: paths, NIC→sector mapping, and linguistic lexicons."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
INTERIM = ROOT / "data" / "interim"
PROCESSED = ROOT / "data" / "processed"
FIG = ROOT / "outputs" / "figures"
TAB = ROOT / "outputs" / "tables"
for p in (INTERIM, PROCESSED, FIG, TAB):
    p.mkdir(parents=True, exist_ok=True)

FY_ORDER = ["FY2022-23", "FY2023-24", "FY2024-25", "FY2025-26"]

# ---------------------------------------------------------------------------
# NIC-2008 division (2-digit) → analysis sector. Groups are coarse enough to
# give ≥20 filers per sector-year, which the sector-relative z-scores need.
# ---------------------------------------------------------------------------
_SECTOR_RANGES = [
    ((1, 3), "Agri & Food"), ((10, 12), "Agri & Food"),
    ((5, 9), "Oil, Gas & Mining"), ((19, 19), "Oil, Gas & Mining"),
    ((13, 15), "Textiles & Apparel"),
    ((16, 18), "Other Manufacturing"), ((31, 33), "Other Manufacturing"),
    ((20, 20), "Chemicals & Plastics"), ((22, 22), "Chemicals & Plastics"),
    ((21, 21), "Pharma & Healthcare"), ((86, 88), "Pharma & Healthcare"),
    ((23, 23), "Cement & Building Materials"),
    ((24, 25), "Metals & Mining Products"),
    ((26, 27), "Electrical & Electronics"),
    ((28, 28), "Capital Goods"), ((30, 30), "Capital Goods"),
    ((29, 29), "Automobiles & Components"),
    ((35, 39), "Power & Utilities"),
    ((41, 43), "Construction & Real Estate"), ((68, 68), "Construction & Real Estate"),
    ((45, 47), "Trade & Retail"),
    ((49, 53), "Transport & Logistics"),
    ((58, 63), "IT, Telecom & Media"),
    ((64, 66), "Financial Services"),
    ((55, 56), "Services (Other)"), ((69, 99), "Services (Other)"),
]
HIGH_IMPACT = {"Oil, Gas & Mining", "Cement & Building Materials", "Metals & Mining Products",
               "Power & Utilities", "Chemicals & Plastics", "Other Manufacturing", "Textiles & Apparel"}


def nic_to_sector(code) -> str:
    try:
        div = int(re.sub(r"\D", "", str(code))[:2])
    except ValueError:
        return "Unclassified"
    for (lo, hi), name in _SECTOR_RANGES:
        if lo <= div <= hi:
            return name
    return "Unclassified"


# ---------------------------------------------------------------------------
# Lexicons. Sources: hedges/uncertainty (Hyland 2005; Loughran & McDonald 2011
# uncertainty list), obfuscation & impression management in environmental
# disclosure (Cho, Roberts & Patten 2010), aspirational "cheap talk"
# (Bingler et al. 2022).
# ---------------------------------------------------------------------------
HEDGES = r"""approximately|about|around|roughly|generally|largely|mostly|mainly|relatively|somewhat|
fairly|nearly|almost|possibly|potentially|probably|likely|perhaps|may|might|could|would|should|
various|several|numerous|many|some|certain|appropriate|adequate|as far as possible|wherever possible|
where feasible|to the extent possible|if any|as applicable|where applicable|periodically|regularly"""
ASPIRATIONAL = r"""strive|strives|striving|endeavou?r|endeavou?rs|aim|aims|aiming|aspire|aspires|aspiration|
intend|intends|plan to|plans to|seek|seeks|seeking|committed to|commitment to|dedicated to|
journey|towards|continue to|continues to|focus on|focuses on|efforts?|initiatives?|explore|exploring|
envisage|envisages|endeavour|pledge|pledges|ambition|ambitious|vision|path to"""
PUFFERY = r"""best|leading|leader|world[- ]class|best[- ]in[- ]class|pioneer\w*|significant(?:ly)?|substantial(?:ly)?|
considerabl[ey]|remarkabl[ey]|tremendous|immense|excellent|outstanding|exemplary|robust|
eco[- ]friendly|environment(?:ally)?[- ]friendly|green(?:er|est)?|clean(?:er)?|planet|
sustainable future|greener future|carbon[- ]neutral|net[- ]zero|climate[- ]positive|zero[- ]waste"""

UNITS = r"""%|per ?cent|percent|tco2e?|tonnes?|tons?|mt|kt|gj|tj|mwh|kwh|gwh|mw|kw|gw|kl|kilo ?lit(?:re|er)s?|
lit(?:re|er)s?|m3|cubic|kg|crore|lakh|mn|million|billion|hectares?|acres?|trees|saplings"""

RE_HEDGE = re.compile(r"\b(?:" + HEDGES.replace("\n", "") + r")\b", re.I)
RE_ASPIRE = re.compile(r"\b(?:" + ASPIRATIONAL.replace("\n", "") + r")\b", re.I)
RE_PUFF = re.compile(r"\b(?:" + PUFFERY.replace("\n", "") + r")\b", re.I)
# (?![a-z]) instead of \b: a word boundary never matches after "%" followed by a space or punctuation
RE_QUANT = re.compile(r"\d[\d,]*(?:\.\d+)?\s*(?:metric\s+|lakh\s+|million\s+|crore\s+)?(?:" + UNITS.replace("\n", "") + r")(?![a-z])", re.I)
RE_NUMBER = re.compile(r"\b\d[\d,]*(?:\.\d+)?\b")
RE_YEAR = re.compile(r"\b(?:FY\s?)?20[1-5]\d\b|\bFY\s?\d{2}\b", re.I)
RE_BASELINE = re.compile(r"\bbase(?:line|[- ]year)\b|\bcompared (?:to|with)\b|\bfrom (?:FY\s?)?20\d\d\b|\bvis[- ]a[- ]vis\b|\bover (?:the )?previous year\b", re.I)
RE_FUTURE = re.compile(r"\b(?:will|shall|by 20[2-7]\d|target(?:s|ed|ing)?|goal|roadmap|going forward|in the coming years)\b", re.I)
RE_ENV = re.compile(r"\b(?:emission|carbon|ghg|climate|energy|renewable|solar|wind|water|waste|recycl|plastic|biodivers|pollut|effluent|decarboni|net[- ]zero|scope [123]|environment)", re.I)
RE_SENT_SPLIT = re.compile(r"(?<=[.!?;])\s+(?=[A-Z(•\-])|\s*•\s*|\s+\d+\.\s+(?=[A-Z])")
