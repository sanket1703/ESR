"""Stage 1b/2 — Constrained NLP extraction + statistically grounded text features.

The language models here are used ONLY as narrow classifiers (is this sentence an
environmental claim? is it a commitment? is it specific?). No model is asked for a
judgement about greenwashing. All downstream risk features are transparent
ratios computed from these sentence-level tags plus auditable lexicons.

Sentence-level models (all published, peer-reviewed):
  climatebert/environmental-claims                      (Stammbach et al., 2023)
  climatebert/distilroberta-base-climate-commitment     (Bingler et al., 2022/2023)
  climatebert/distilroberta-base-climate-specificity    (Bingler et al., 2022/2023)
  climatebert/distilroberta-base-climate-sentiment      (Bingler et al., 2022/2023)
  sentence-transformers/all-MiniLM-L6-v2                (embeddings; topic mapping, consistency)

Output: data/interim/sentences.parquet   (one row per environmental sentence)
        data/processed/text_features.parquet (one row per filing)
"""
import os
import sys
import time

import numpy as np
import pandas as pd
import torch

sys.path.insert(0, os.path.dirname(__file__))
from common import (FY_ORDER, INTERIM, PROCESSED, RE_ASPIRE, RE_BASELINE, RE_ENV, RE_FUTURE,  # noqa: E402
                    RE_HEDGE, RE_NUMBER, RE_PUFF, RE_QUANT, RE_SENT_SPLIT, RE_YEAR, ROOT)

os.environ.setdefault("HF_HOME", str(ROOT / "models" / "hf"))
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
from transformers import AutoModelForSequenceClassification, AutoTokenizer  # noqa: E402
from sentence_transformers import SentenceTransformer  # noqa: E402

# CPU with fixed-length token buckets: on an 8 GB machine MPS stalls under unified-memory
# pressure (measured 25 sent/s vs 162 sent/s on CPU for the same 3,000 sentences).
DEVICE = "cpu"
torch.set_num_threads(os.cpu_count() or 8)
BUCKET = 16  # pad every batch up to the next multiple of 16 tokens → few distinct shapes

# Environment-related BRSR narrative fields (Principle 6 + director statement + targets).
ENV_BLOCKS = ["StatementByDirector", "ProjectRelatedToReducingGreenHouse", "NotesPrinciple6",
              "WasteManagementPractices", "ZeroLiquidDischarge", "AdverseImpactToTheEnvironment",
              "ImprovementsInEnvironmental", "SpecificCommitmentsGoalsAndTargets",
              "PerformanceOfTheEntityAgainstTheSpecificCommitments", "Biodiversity", "SafelyReclaim",
              "Energy", "Water", "Emission", "Environment", "Climate"]
EXCLUDE = "NameOfTheExternalAgency|WebLink|Weblink|RemarksForAssurance|NotApplicable|ProcessesForConsultation"

# BRSR Core attributes (SEBI circular July 2023) — targets for constrained claim→KPI mapping.
BRSR_CORE_TOPICS = {
    "GHG emissions": "greenhouse gas emissions, carbon footprint, scope 1 scope 2 scope 3 emissions, decarbonisation, net zero, carbon neutral",
    "Energy": "energy consumption, energy efficiency, renewable energy, solar power, wind power, electricity savings, fuel",
    "Water": "water withdrawal, water consumption, water recycling, rainwater harvesting, zero liquid discharge, effluent treatment",
    "Waste & circularity": "waste generation, waste recycling, plastic waste, hazardous waste, e-waste, circular economy, extended producer responsibility",
    "Biodiversity & land": "biodiversity, tree plantation, afforestation, ecology, land restoration, protected areas",
    "Air & pollution": "air emissions, particulate matter, NOx SOx, pollution control, dust suppression",
    "Governance & policy": "environmental policy, environmental management system, ISO 14001, board oversight of sustainability, ESG committee",
}


def split_sentences(text: str):
    for s in RE_SENT_SPLIT.split(text):
        s = s.strip(" -•\t")
        n = len(s.split())
        if 6 <= n <= 80:
            yield s


def classify(texts, model_id, batch=32, tok=None, mdl=None):
    tok = tok or AutoTokenizer.from_pretrained(model_id)
    mdl = mdl or AutoModelForSequenceClassification.from_pretrained(model_id).to(DEVICE).eval()
    labels = [mdl.config.id2label[i].lower() for i in range(mdl.config.num_labels)]
    out = np.zeros((len(texts), len(labels)), dtype=np.float32)
    lens = np.array([len(x) for x in tok(list(texts), truncation=True, max_length=128)["input_ids"]])
    order = np.argsort(lens)  # length-sorted batches
    t0 = time.time()
    with torch.inference_mode():
        for i in range(0, len(texts), batch):
            idx = order[i:i + batch]
            L = int(min(128, -(-lens[idx].max() // BUCKET) * BUCKET))
            enc = tok([texts[j] for j in idx], truncation=True, max_length=L, padding="max_length", return_tensors="pt")
            out[idx] = torch.softmax(mdl(**enc).logits.float(), -1).numpy()
            if i and i % (batch * 1000) == 0:
                print(f"  {model_id.split('/')[-1]}: {i}/{len(texts)} ({time.time() - t0:.0f}s)", flush=True)
    return pd.DataFrame(out, columns=labels)


# Official ClimateBERT test splits, used to report extractor accuracy on held-out expert labels.
TEST_SETS = {"climatebert/environmental-claims": "env_claims/test.parquet",
             "climatebert/distilroberta-base-climate-commitment": "cb_climate_commitments_actions/test.parquet",
             "climatebert/distilroberta-base-climate-specificity": "cb_climate_specificity/test.parquet",
             "climatebert/distilroberta-base-climate-sentiment": "cb_climate_sentiment/test.parquet"}


def validate_extractor(model_id):
    from sklearn.metrics import accuracy_score, f1_score
    d = pd.read_parquet(ROOT / "data" / "raw" / TEST_SETS[model_id])
    p = classify(d.text.tolist(), model_id).values.argmax(1)
    if "sentiment" in model_id:
        # dataset card: 0=risk, 1=neutral, 2=opportunity; model config: 0=opportunity, 1=neutral, 2=risk
        p = np.array([2, 1, 0])[p]
    avg = "binary" if p.max() <= 1 and d.label.max() <= 1 else "macro"
    return {"n_test": int(len(d)), "accuracy": round(float(accuracy_score(d.label, p)), 4),
            "f1": round(float(f1_score(d.label, p, average=avg)), 4), "f1_type": avg}


def build_sentences():
    t = pd.read_parquet(INTERIM / "texts.parquet")
    t = t[(t.period == "CY") & t.fy.isin(FY_ORDER)]
    t = t[t.element.str.contains("|".join(ENV_BLOCKS)) & ~t.element.str.contains(EXCLUDE)]
    rows = []
    for r in t.itertuples(index=False):
        for s in split_sentences(r.text):
            rows.append((r.symbol, r.fy, r.element, s))
    df = pd.DataFrame(rows, columns=["symbol", "fy", "element", "sentence"])
    # identical boilerplate sentences inside one filing are counted once
    df = df.drop_duplicates(["symbol", "fy", "sentence"]).reset_index(drop=True)
    print("environmental-field sentences:", len(df))
    return df


def lexical_tags(df):
    s = df.sentence
    df["n_words"] = s.str.split().str.len()
    df["hedge"] = s.str.count(RE_HEDGE)
    df["aspire"] = s.str.count(RE_ASPIRE)
    df["puff"] = s.str.count(RE_PUFF)
    df["quant"] = s.str.contains(RE_QUANT)
    df["has_number"] = s.str.contains(RE_NUMBER)
    df["has_year"] = s.str.contains(RE_YEAR)
    df["baseline"] = s.str.contains(RE_BASELINE)
    df["future"] = s.str.contains(RE_FUTURE)
    df["env_kw"] = s.str.contains(RE_ENV)
    # a sentence is "specific" if it carries a quantity with a unit, or a number anchored to a date/baseline
    df["specific_lex"] = df.quant | (df.has_number & (df.has_year | df.baseline))
    # a sentence is "vague" if it uses hedging/aspirational/puffery language and carries no quantity
    df["vague_lex"] = ((df.hedge + df.aspire + df.puff) > 0) & ~df.quant
    return df


def main():
    cache = INTERIM / "sentences.parquet"
    if cache.exists():
        df = lexical_tags(pd.read_parquet(cache))  # regex tags are cheap: always recompute so lexicon fixes apply
    else:
        base = INTERIM / "sentences_base.parquet"
        df = pd.read_parquet(base) if base.exists() else lexical_tags(build_sentences())
        df.to_parquet(base)
        import json
        val_path = ROOT / "outputs" / "extractor_validation.json"
        val = json.load(open(val_path)) if val_path.exists() else {}
        # claim detector + commitment on every sentence; specificity & sentiment only on claims
        for mid, prefix, scope in [("climatebert/environmental-claims", "claim", "all"),
                                   ("climatebert/distilroberta-base-climate-commitment", "commit", "all"),
                                   ("climatebert/distilroberta-base-climate-specificity", "spec", "claims"),
                                   ("climatebert/distilroberta-base-climate-sentiment", "sent", "claims")]:
            ck = INTERIM / f"sent_{prefix}.parquet"
            if not ck.exists():
                rows = np.arange(len(df)) if scope == "all" else np.where(df.claim_yes >= 0.5)[0]
                t0 = time.time()
                p = classify(df.sentence.values[rows].tolist(), mid)
                p.columns = [f"{prefix}_{c}" for c in p.columns]
                p.index = rows
                p.reindex(np.arange(len(df))).to_parquet(ck)
                print(mid, f"{len(rows)} sentences, {time.time() - t0:.0f}s", flush=True)
            df = pd.concat([df, pd.read_parquet(ck).set_axis(df.index)], axis=1)
            if mid not in val:
                val[mid] = validate_extractor(mid)
                print("  held-out validation:", val[mid], flush=True)
                (ROOT / "outputs").mkdir(exist_ok=True)
                json.dump(val, open(val_path, "w"), indent=2)
        texts = df.sentence.tolist()
        # constrained claim → BRSR Core topic mapping by embedding similarity
        emb = SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2", device=DEVICE)
        E = emb.encode(texts, batch_size=256, normalize_embeddings=True, show_progress_bar=False)
        T = emb.encode(list(BRSR_CORE_TOPICS.values()), normalize_embeddings=True)
        sim = E @ T.T
        df["topic"] = np.array(list(BRSR_CORE_TOPICS))[sim.argmax(1)]
        df["topic_sim"] = sim.max(1)
        np.save(INTERIM / "sentence_embeddings.npy", E.astype(np.float16))
        df.to_parquet(cache)
    print(df.filter(regex="^(claim|commit|spec|sent)_").describe().T[["mean"]])
    aggregate(df)


def aggregate(df):
    # label names from the model configs: claim {no,yes}, commitment {no,yes},
    # specificity {non,spec}, sentiment {opportunity,neutral,risk}
    # environmental claim = ClimateBERT claim detector AND an environmental keyword; the detector
    # alone also fires on generic social "positive impact" statements in director letters
    df["is_claim"] = (df.claim_yes >= 0.5) & df.env_kw
    df["is_commit"] = df.commit_yes >= 0.5
    df["cb_specific"] = df.spec_spec >= 0.5
    df["opportunity"] = df.sent_opportunity >= 0.5

    g = df.groupby(["symbol", "fy"])
    cl = df[df.is_claim].groupby(["symbol", "fy"])
    feat = pd.DataFrame({
        "n_env_sent": g.size(),
        "env_words": g.n_words.sum(),
        "n_claims": cl.size(),
        "claim_share": g.is_claim.mean(),
        # --- the four thesis features (claim-level) ---
        "vagueness_ratio": cl.vague_lex.mean(),                   # share of claims that are hedged/aspirational/puffed and unquantified
        "specificity_index": cl.specific_lex.mean(),              # share of claims with number+unit, or number+date/baseline
        "cb_specificity": cl.cb_specific.mean(),                  # ClimateBERT specificity (model-based cross-check)
        "hedge_density": cl.hedge.sum() / cl.n_words.sum() * 100,  # hedges per 100 claim words
        "puffery_density": cl.puff.sum() / cl.n_words.sum() * 100,
        "aspiration_density": cl.aspire.sum() / cl.n_words.sum() * 100,
        "commitment_share": g.is_commit.mean(),
        "commit_unquantified": df[df.is_commit].groupby(["symbol", "fy"]).apply(lambda x: (~x.quant & ~x.has_year).mean()),
        "future_share": cl.future.mean(),
        "baseline_share": cl.baseline.mean(),
        "opportunity_tone": cl.opportunity.mean(),                 # share of claims framed as opportunity (ClimateBERT sentiment)
        "topic_ghg_share": cl.topic.apply(lambda x: (x == "GHG emissions").mean()),
    }).reset_index()
    feat["n_claims"] = feat.n_claims.fillna(0)
    feat.to_parquet(PROCESSED / "text_features_basic.parquet")
    print(feat.describe().T[["count", "mean", "50%"]])


if __name__ == "__main__":
    main()
