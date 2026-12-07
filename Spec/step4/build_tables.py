"""Step 4 under Data Contract v1.4: one run's 03B file -> L1 record -> L2 event -> event_signal -> L3 weekly,
built one reporting week at a time (section 8.4: events closed per week, late articles, cumulative tables).

Usage: python build_tables.py <project folder> <run folder> <output folder> [Keyword Master file name]
  <run folder> holds the notebook outputs (00I, 01, 03B, run_manifest_discovery.json).

Rules: Data Contract v1.4 sections 3.2 (03B-v3 columns), 3.5 (03B-v4 columns), 4.1-4.7 (L1), 5.1-5.4 (event, actions,
priority) and 6.1-6.2 (event_signal, weekly signal). Categories, product terms and suppliers are read
from the Keyword Master at run time (rule 4.4); nothing is assigned by an LLM.
From 2026-11-01 (5.2, 5.3, 6.2, 6.4): events and product families carry display_page (Upstream context for the
Foundry & Advanced Packaging subcategory, Category otherwise) and lead_time_table_subcategory (Keyword Master,
Component_Taxonomy column C). Upstream context events take rule U1 (NO_ACTION), are ranked apart, are never top
events and are left out of the weekly category and subcategory signals.
Writes <output folder>/weekly/<YYYY-Www>/ (that week's tables) and <output folder>/cumulative/ (all weeks; rows of
the weeks this run covers are replaced, so a rerun is safe). Power BI reads cumulative/.
"""
import json
import math
import re
import sys
from collections import Counter
from datetime import date, datetime, timedelta
from enum import Enum
from pathlib import Path
from typing import Optional

import pandas as pd
from pydantic import BaseModel, Field, ValidationError

sys.path.insert(0, str(Path(__file__).parent))
import contract_rules as c
import taxonomy as tx

PROJECT, RUN, DEST = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
DEST.mkdir(parents=True, exist_ok=True)

# ----------------------------------------------------------------------------- settings
MERGE_WINDOW_DAYS = 7                 # rule 5.1, step 2
LEAN_WEEKS_NEEDED, LEAN_WEEKS_LOOKBACK = 2, 3   # section 5.3: leaned that way in 2 of the last 3 weeks
KEYWORD_MASTER = PROJECT / "Key Master" / (sys.argv[4] if len(sys.argv) > 4 else "Keyword_Master_sample.xlsx")
FOUNDRY_SUBCATEGORY = "Foundry & Advanced Packaging"
FOUNDRY_FAMILY = "Foundry services"
# Upstream context (contract 5.2, 5.3, 6.2, 6.4; decided 2026-11-01): events of these subcategories are background on
# the supply chain upstream of the components a buyer purchases. A constant here, not a Keyword Master column; the
# Affects Category column of the 2026-11-01 edition is not read (8.2, item 17 open).
UPSTREAM_SUBCATEGORIES = {"Foundry & Advanced Packaging"}
CATEGORY_PAGE, UPSTREAM_PAGE = "Category", "Upstream context"


def page_of(subcategory):
    """display_page of an event or product family: Upstream context, or Category."""
    return UPSTREAM_PAGE if subcategory in UPSTREAM_SUBCATEGORIES else CATEGORY_PAGE


GENERIC_FAB_TERMS = {"fab", "wafer fab", "semiconductor fab", "semiconductor manufacturing", "semiconductor production",
                     "semiconductor fabrication", "semiconductor capacity", "chip manufacturing", "chip production",
                     "chipmaking", "ic manufacturing"}
# Rule 4.4 item 5 (2026-11-02): a fab may also be named only by its wafers ("Semiconductor wafer" for "Micron's ID1 fab
# is scheduled to begin wafer output", 03B-v7 run of 2026-11-01); these count when the evidence names a fab.
WAFER_FAMILY = "Wafers"
GENERIC_WAFER_TERMS = {"wafers", "wafer", "silicon wafer", "300mm wafer"}
FAB_WORD = re.compile(r"\bfabs?\b", re.I)
LEAD_TIME = c.LEAD_TIME

# ----------------------------------------------------------------------------- inputs
raw = pd.read_csv(RUN / "03B_web_intelligence_raw_openai.csv")
articles = pd.read_csv(RUN / "01_web_articles_staging.csv")
checkpoint = pd.read_csv(RUN / "00I_public_access_and_date_filter_log.csv", low_memory=False)
manifest = json.load(open(RUN / "run_manifest_discovery.json"))
SCHEMA = raw["schema_version"].dropna().iloc[0] if "schema_version" in raw else "03B-v1"
MODEL_COLUMNS = SCHEMA in ("03B-v3", "03B-v4", "03B-v5", "03B-v6", "03B-v7")   # section 3.2: timeframe, magnitude and period come from the model
MODEL_V4 = SCHEMA in ("03B-v4", "03B-v5", "03B-v6", "03B-v7")   # section 3.5: supplier, driver class and lifecycle stage come from the model
MODEL_V5 = SCHEMA in ("03B-v5", "03B-v6", "03B-v7")   # section 3.5 (2026-10-29): signal role, comparison base, what a count counts
MODEL_V6 = SCHEMA in ("03B-v6", "03B-v7")   # section 3.5 (2026-10-30): magnitude_kind (change or level)
MODEL_V7 = SCHEMA == "03B-v7"         # section 3.5 (2026-11-01): both ends of a stated range
WINDOW = (date.fromisoformat(manifest["publication_start_date"]), date.fromisoformat(manifest["publication_end_date"]))

TAX = tx.Taxonomy(KEYWORD_MASTER)
MEMORY_FAB = TAX.classify_entity("memory chips")     # rule 4.4, memory fabs (2026-11-01)
MACROS = TAX.categories

# source_name: the Source Master name the checkpoint recorded for the article's candidate page.
article_source = articles[["article_id", "candidate_id"]].merge(
    checkpoint[["candidate_id", "source_name"]], on="candidate_id", how="left").set_index("article_id").source_name


# Evidence QA (section 3.3), the same normalization as notebook Cell 15. Records the notebook marked NOT_FOUND are
# checked again here, so a later widening of the permitted normalization reaches older runs without a new LLM run.
import unicodedata


def normalize_evidence(text):
    text = unicodedata.normalize("NFKC", str(text))
    text = re.sub(r"[\u2018\u2019\u201A\u201B\u2032]", "'", text)
    text = re.sub(r"[\u201C\u201D\u201E\u201F\u2033]", '"', text)
    text = re.sub(r"[\u2010-\u2015\u2212]", "-", text)
    text = re.sub(r"[\u200b-\u200f\u2060\ufeff\u00ad]", "", text)
    text = re.sub(r"\s+([.,;:!?)\]])", r"\1", text)
    text = re.sub(r"([(\[])\s+", r"\1", text)
    return " ".join(text.split()).casefold()


chunk_file = RUN / "02_web_chunks.csv"
CHUNK_TEXT = pd.read_csv(chunk_file, usecols=["chunk_id", "chunk_text"]).set_index("chunk_id").chunk_text if chunk_file.exists() else {}


def recheck_evidence(status, evidence, chunk_id):
    if status != "NOT_FOUND" or chunk_id not in CHUNK_TEXT:
        return status
    return "NORMALIZED_MATCH" if normalize_evidence(evidence) in normalize_evidence(CHUNK_TEXT[chunk_id]) else "NOT_FOUND"


def none_if_nan(value):
    return None if value is None or (isinstance(value, float) and math.isnan(value)) else value


def magnitude_from_model(value, unit, counted=None, direction=None, comparison_base=None, kind=None, low=None, high=None,
                         to=None):
    """Display text of a record's magnitude; with `to` (03B-v7, rule 34: a change from A to B), the level reached is
    added: "-$13-18 (to $30)", "+5 fabs a year (to 9)"."""
    text = _magnitude_text(value, unit, counted, direction, comparison_base, kind, low, high)
    to = none_if_nan(to)
    if text is None or to is None:
        return text
    number = f"{to:,.15g}"
    reached = f"${to:,.0f}" if none_if_nan(unit) == "usd" else (f"{number}%" if unit == "percent" else number)
    return f"{text} (to {reached})"


def _magnitude_text(value, unit, counted=None, direction=None, comparison_base=None, kind=None, low=None, high=None):
    """03B-v3 magnitude_value + magnitude_unit as display text ("5%", "$20,000", "20 weeks"); from 03B-v5 a count
    says what it counts ("50,000 wafers per month"). A change carries its sign ("+5%", "+5 fabs a year"), a level
    does not ("52 weeks", "50,000 wafers per month") (2026-10-30). The model's magnitude_kind decides (03B-v6);
    without it, a percent or a value with a comparison base is a change and anything else a level, because the
    model often gives lead times, capacities and prices as levels (run 9c18b52b: 22 of 23 lead times in weeks).
    From 03B-v7 a stated range is written with both ends ("14-18 weeks", "+3-10%") (2026-11-01)."""
    value, unit, counted = none_if_nan(value), none_if_nan(unit), none_if_nan(counted)
    low, high = none_if_nan(low), none_if_nan(high)
    if value is None:
        return None
    kind = none_if_nan(kind) or ("change" if unit == "percent" or none_if_nan(comparison_base) else "level")
    sign = {"Increasing": "+", "Decreasing": "-"}.get(direction, "") if kind == "change" else ""
    value = abs(value) if sign else value
    fmt = lambda v: f"{v:g}" if abs(v) < 1e4 else f"{v:,.0f}"
    number = fmt(value)
    if low is not None and high is not None and low != high:
        span = f"{fmt(abs(low) if sign else low)}-{fmt(abs(high) if sign else high)}"
        if unit == "usd":
            return f"{sign}${span}"
        suffix = {"percent": "%", "weeks": " weeks", "times": "x"}.get(unit, f" {counted}" if unit == "units" and counted else f" {unit or ''}")
        return f"{sign if unit != 'times' else ''}{span}{suffix}".strip()
    if unit == "units" and counted:
        return f"{sign}{number} {counted}"
    if unit == "times":                  # a multiple (03B-v7, 2026-11-01): "12.5x", never signed
        return f"{number}x"
    if sign and unit == "usd":
        return f"{sign}${value:,.0f}"
    return {"percent": f"{sign}{number}%", "usd": f"${value:,.0f}", "weeks": f"{sign}{number} weeks"}.get(unit, f"{sign}{number} {unit or ''}".strip())


def lead_time_multiple_as_percent(sig_type, value, unit, kind, low, high):
    """Section 3.5 (2026-11-03): a lead time is sized in weeks or as a percent change, so a multiple ("lead times
    have doubled", 2x, run c3b82beb) becomes the percent change it states: 2x -> 100%, 0.5x -> 50% (the sign comes
    from the direction, as for any percent). The model's values stay in record_audit.magnitude_converted."""
    value, unit, kind, low, high = (none_if_nan(v) for v in (value, unit, kind, low, high))
    size = {"value": value, "unit": unit, "kind": kind, "low": low, "high": high, "converted": None}
    if sig_type != LEAD_TIME or unit != "times" or value is None:
        return size
    pct = lambda v: None if v is None else round(abs(v - 1) * 100, 6)
    span = f"{low:g}-{high:g}x" if low is not None and high is not None and low != high else f"{value:g}x"
    size.update(value=pct(value), unit="percent", kind="change", low=pct(low), high=pct(high),
                converted=f"{span} as a percent change")
    if size["low"] is not None and size["high"] is not None and size["low"] > size["high"]:
        size["low"], size["high"] = size["high"], size["low"]
    return size


# ----------------------------------------------------------------------------- L1: one row per record
rows, audit = [], []
for r in raw.itertuples(index=False):
    pub, precision, fmt = c.parse_publication_date(r.publication_date)
    sig_type, sig_note = c.signal_type(r.raw_signal, r.evidence)
    life_rule = c.lifecycle_status(sig_type, r.evidence)
    life = life_rule
    if MODEL_V4 and sig_type == "Lifecycle":
        life = none_if_nan(r.raw_lifecycle_status) or "Unknown"
    size = lead_time_multiple_as_percent(sig_type, getattr(r, "magnitude_value", None), getattr(r, "magnitude_unit", None),
                                         getattr(r, "raw_magnitude_kind", None), getattr(r, "raw_magnitude_low", None),
                                         getattr(r, "raw_magnitude_high", None))
    if MODEL_COLUMNS:
        period = none_if_nan(r.reference_period)
        magnitude = magnitude_from_model(size["value"], size["unit"], getattr(r, "raw_magnitude_counted", None),
                                         r.raw_direction, getattr(r, "raw_comparison_base", None),
                                         size["kind"], size["low"], size["high"],
                                         getattr(r, "raw_magnitude_to", None))
        frame = r.timeframe if r.timeframe in ("Current", "Forward") else c.timeframe(r.evidence, c.reference_period(r.evidence), pub)
    else:
        period = c.reference_period(r.evidence)
        magnitude = c.magnitude_text(r.evidence)
        frame = c.timeframe(r.evidence, period, pub)
    # Rule 4.3 (2026-10-29): the reference period read as dates decides Historical (ended more than 45 days
    # before publication; not counted) and corrects a Current record whose period lies after publication.
    pub_day = pub.astimezone(c.REPORTING_TZ).date() if pub is not None else None
    span = c.period_range(period, pub_day, frame)
    frame, frame_from = c.timeframe_with_period(frame, span, pub_day, r.evidence, period)
    # 03B-v5 (2026-10-29): only what the article reports as news counts; a past event told without a period is
    # Historical as well (rule 4.3), a scene-setting remark is kept for audit only (rule 4.7).
    role = none_if_nan(getattr(r, "raw_signal_role", None)) if MODEL_V5 else None
    if role == "historical" and frame != "Historical":
        frame, frame_from = "Historical", "signal_role historical"
    match = TAX.classify_entity(r.raw_entity)
    family, sub, macro = (match.family, match.subcategory, match.category) if match else (None, None, tx.UNMAPPED)
    rule_supplier, rule_supplier_from, rule_spelling = TAX.supplier(r.raw_entity, r.evidence, macro)
    rule_driver, rule_driver_from = c.driver_class(r.raw_driver, r.evidence, sig_type)
    # Rule 4.6 (v1.2): for a foundry entity the evidence names the entity, not a cause.
    if rule_driver_from == "evidence" and rule_driver == "Technology_Manufacturing" and sub == FOUNDRY_SUBCATEGORY:
        rule_driver, rule_driver_from = c.UNKNOWN_DRIVER, "evidence names the foundry entity"
    supplier, supplier_from, supplier_spelling = rule_supplier, rule_supplier_from, rule_spelling
    suppliers = [rule_supplier] if rule_supplier else []
    unknown = []
    driver, driver_from = rule_driver, rule_driver_from
    if MODEL_V4:
        # The model's suppliers ("Samsung; Intel; TSMC") are each mapped to the Suppliers sheet; a company
        # not on the sheet is left out. A supplier named in raw_entity itself ("Samsung HBM3E") comes first.
        entity_name, entity_spelling = TAX.first_supplier(r.raw_entity)
        named = [n.strip() for n in str(none_if_nan(r.raw_suppliers) or "").split(";") if n.strip()]
        mapped = [TAX.first_supplier(n)[0] for n in named]
        suppliers = list(dict.fromkeys([entity_name] * bool(entity_name) + [m for m in mapped if m]))
        unknown = [n for n, m in zip(named, mapped) if not m]
        supplier = suppliers[0] if suppliers else None
        supplier_from = ("raw_entity" if entity_name else "raw_suppliers") if suppliers else (
            "raw_suppliers not on Suppliers sheet" if named else None)
        supplier_spelling = entity_spelling if entity_name else (named[mapped.index(supplier)] if supplier in mapped else None)
        model_driver = none_if_nan(r.raw_driver_class)
        if model_driver in c.DRIVER_CLASSES:
            driver, driver_from = model_driver, "raw_driver_class"
    # Rule 4.4 (2026-11-01): a generic manufacturing term ("fab", "semiconductor manufacturing") maps to Foundry
    # services, but the fab of a supplier that makes memory only (Micron, SK hynix, Kioxia) is a memory fab:
    # "Micron fab capacity" -> Memory chips. A supplier also in another group (Samsung) or none keeps the mapping.
    # From 2026-11-02 also a generic wafer term when the evidence names a fab ("Micron's ID1 fab ... wafer output").
    generic_fab = match and ((match.family == FOUNDRY_FAMILY and match.term.lower() in GENERIC_FAB_TERMS)
                             or (match.family == WAFER_FAMILY and match.term.lower() in GENERIC_WAFER_TERMS
                                 and FAB_WORD.search(str(r.evidence))))
    if (generic_fab and suppliers
            and all(TAX.suppliers.get(name, {}).get("groups") == ["Memory"] for name in suppliers)):
        family, sub, macro = MEMORY_FAB.family, MEMORY_FAB.subcategory, MEMORY_FAB.category
        audit_fab = f"memory fab: {'; '.join(suppliers)}"
    else:
        audit_fab = None
    match_status = recheck_evidence(none_if_nan(getattr(r, "evidence_match_status", None)), r.evidence, r.chunk_id)
    evidence_found = bool(r.evidence_found) or match_status == "NORMALIZED_MATCH"
    # A product launch is not a lifecycle signal (rule 4.3, 2026-10-26): kept for audit, never counted.
    launch = sig_type == "Lifecycle" and life == "Launch"
    historical = frame == "Historical"
    background = role == "background"
    countable = (r.confidence in ("High", "Medium") and evidence_found and macro != tx.UNMAPPED and not launch
                 and not historical and not background)   # rule 4.7
    excluded = ("Product launch (not a lifecycle signal)" if launch else "Unmapped" if macro == tx.UNMAPPED
                else "Quote not found" if not evidence_found
                else "Low confidence" if r.confidence not in ("High", "Medium")
                else "Historical period" if historical else "Background remark" if background else "")
    rows.append({
        "run_id": r.run_id, "record_id": r.record_id, "article_id": r.article_id, "chunk_id": r.chunk_id,
        "article_title": r.article_title, "source_url": r.source_url, "evidence": r.evidence,
        "confidence": r.confidence, "evidence_found": evidence_found,
        "raw_entity": r.raw_entity, "raw_signal": r.raw_signal, "raw_direction": r.raw_direction,
        "source_name": article_source.get(r.article_id) or str(r.source),
        "pub_datetime_utc": pub, "date_precision": precision, "week_start": c.week_start(pub, precision),
        "signal_type": sig_type, "market_effect": c.market_effect(sig_type, r.raw_direction, life),
        "timeframe": frame, "lifecycle_status": life,
        "product_family": family, "subcategory": sub, "macro_category": macro,
        "supplier": supplier, "suppliers": suppliers, "driver_class": driver,
        "magnitude_text": magnitude, "reference_period": period,
        "period_start": span[0] if span else None, "period_end": span[1] if span else None,
        "signal_role": role, "comparison_base": none_if_nan(getattr(r, "raw_comparison_base", None)) if MODEL_V5 else None,
        "magnitude_counted": none_if_nan(getattr(r, "raw_magnitude_counted", None)) if MODEL_V5 else None,
        "magnitude_kind": size["kind"] if MODEL_V6 else None,
        "magnitude_low": size["low"] if MODEL_V7 else None,
        "magnitude_high": size["high"] if MODEL_V7 else None,
        "magnitude_to": none_if_nan(getattr(r, "raw_magnitude_to", None)) if MODEL_V7 else None,
        "magnitude_value": size["value"],
        "magnitude_unit": size["unit"],
        "is_countable": countable,
    })
    audit.append({
        "run_id": r.run_id, "record_id": r.record_id, "schema_version": SCHEMA, "date_format": fmt,
        "signal_type_note": sig_note, "raw_driver": none_if_nan(r.raw_driver),
        "matched_term": match.term if match else None, "match_kind": match.kind if match else None,
        "family_remapped": audit_fab, "magnitude_converted": size["converted"],
        "supplier_found_in": supplier_from, "supplier_spelling": supplier_spelling, "driver_decided_by": driver_from,
        "evidence_match_status": match_status,
        "evidence_match_status_03b": none_if_nan(getattr(r, "evidence_match_status", None)),
        "raw_suppliers": none_if_nan(getattr(r, "raw_suppliers", None)),
        "raw_suppliers_not_on_sheet": "; ".join(unknown) if MODEL_V4 and unknown else None,
        # Rule values kept as a cross-check for 03B-v4 files (section 3.5).
        "rule_supplier": rule_supplier, "rule_driver_class": rule_driver, "rule_lifecycle_status": life_rule,
        "timeframe_decided_by": frame_from, "not_counted_because": excluded, "in_event_layer": countable and pub is not None,
    })
record = pd.DataFrame(rows)
record_audit = pd.DataFrame(audit)

# Rule 4.7 (2026-10-29): one countable record per article for the same evidence, signal type, effect and product
# family. A page that carries its text twice (run 9c18b52b: 98 of 439 countable records were such copies, 96 of
# them from Sourceability) or two entities of one family in one sentence would otherwise count one signal twice.
same_signal = pd.Series(list(zip(record.article_id, record.evidence.map(normalize_evidence), record.signal_type,
                                 record.market_effect, record.macro_category, record.subcategory.fillna(""),
                                 record.product_family.fillna(""))), index=record.index)
# Refined 2026-11-01: within one chunk, records naming different components are kept ("DDR2 and DDR3" are two
# records by rule, not a copy); a copy is the same evidence in another chunk of the article (the page's repeated
# text), or the same component again in the same chunk.
kept_by_key = {}
duplicate_of = []
for i, key in same_signal.items():
    if not record.at[i, "is_countable"]:
        duplicate_of.append(None)
        continue
    chunk, entity = record.at[i, "chunk_id"], str(record.at[i, "raw_entity"]).strip().lower()
    match = next((rid for rid, kept_chunk, kept_entity in kept_by_key.get(key, [])
                  if kept_chunk != chunk or kept_entity == entity), None)
    duplicate_of.append(match)
    if match is None:
        kept_by_key.setdefault(key, []).append((record.at[i, "record_id"], chunk, entity))
record_audit["duplicate_of"] = duplicate_of
is_copy = record_audit.duplicate_of.notna().values
# The kept record takes every supplier its copies named, and a stated size when it has none (the model can
# fill these in one copy only: "46 weeks" for an FPGA lead time on run 9c18b52b).
row_of = {rid: i for i, rid in record.record_id.items()}
for i, kept in zip(record.index[is_copy], record_audit.duplicate_of[is_copy]):
    k = row_of[kept]
    merged = list(dict.fromkeys(list(record.at[k, "suppliers"]) + list(record.at[i, "suppliers"])))
    record.at[k, "suppliers"] = merged
    record.at[k, "supplier"] = merged[0] if merged else None
    if none_if_nan(record.at[k, "magnitude_text"]) is None and none_if_nan(record.at[i, "magnitude_text"]) is not None:
        for column in ("magnitude_text", "magnitude_value", "magnitude_unit"):
            record.at[k, column] = record.at[i, column]
record.loc[is_copy, "is_countable"] = False
record_audit.loc[is_copy, "not_counted_because"] = "Duplicate record"
record_audit.loc[is_copy, "in_event_layer"] = False


# ----------------------------------------------------------------------------- reporting weeks (section 8.4)
def monday(day):
    return day - timedelta(days=day.weekday())


def week_label(week):
    year, number, _ = week.isocalendar()
    return f"{year}-W{number:02d}"


# The run covers the reporting weeks its publication window touches. A record published before the
# first of them is a late article; one published after the last waits for the next run.
REPORT_WEEKS = []
week = monday(WINDOW[0])
while week <= monday(WINDOW[1]):
    REPORT_WEEKS.append(week)
    week += timedelta(days=7)
FIRST_WEEK, LAST_WEEK = REPORT_WEEKS[0], REPORT_WEEKS[-1]
record["is_late"] = record.week_start.map(lambda w: w is not None and w < FIRST_WEEK)
waits = record.week_start.map(lambda w: w is not None and w > LAST_WEEK)
# Daily discovery takes no article published more than 7 days before it is first seen (8.4); the same cap here.
LATE_CAP = FIRST_WEEK - timedelta(days=7)
too_old = record.is_late & record.pub_datetime_utc.map(lambda p: p is not None and p.date() < LATE_CAP)


def run_time(week):
    """The Monday 07:00 America/Los_Angeles after the reporting week: when its weekly run happens."""
    local = datetime.combine(week + timedelta(days=7), datetime.min.time()).replace(hour=7, tzinfo=c.REPORTING_TZ)
    return local.astimezone(c.UTC)


# ----------------------------------------------------------------------------- L2: clustering rule v1 (5.1)
def combine_effects(effects):
    effects = set(effects)
    if {"Tightening", "Easing"} <= effects:
        return "Mixed"
    return "Tightening" if "Tightening" in effects else "Easing" if "Easing" in effects else "Neutral"


def most_frequent(values, ignore=()):
    counts = Counter(v for v in values if none_if_nan(v) is not None and v not in ignore)
    return counts.most_common(1)[0][0] if counts else None


def family_key(family, subcategory):
    """The product family, or "[subcategory]" when the record names no family."""
    return family if none_if_nan(family) is not None else f"[{subcategory}]"


def cluster(frame):
    """Rule 5.1, fact-level (decided 2026-10-29): an event is one market claim about one product family in one
    reporting week - the same category, product family, signal type, effect and timeframe (Current or Forward,
    forecasts of any horizon together), within 7 days. Suppliers do not split a claim (2026-11-01): they are its
    attribute, every supplier named by its records. Returns the clusters, earliest first."""
    frame = frame.copy()
    frame["cluster_key"] = [family_key(f, s) for f, s in zip(frame.product_family, frame.subcategory)]
    claim = ["macro_category", "cluster_key", "signal_type", "market_effect", "timeframe"]
    candidates = []
    for (article_id, macro, key, sig, effect, frame_), group in frame.groupby(["article_id"] + claim, sort=False):
        candidates.append({"article_id": article_id, "macro": macro, "key": key, "claim": (sig, effect, frame_),
                           "start": group.pub_datetime_utc.min(), "suppliers": {n for names in group.suppliers for n in names},
                           "effect": effect, "record_ids": list(group.record_id), "late": bool(group.is_late.any())})
    candidates.sort(key=lambda cand: (cand["start"], cand["article_id"], str(cand["key"]), cand["claim"]))
    clusters = []
    for cand in candidates:
        for ev in clusters:
            if (ev["macro"] == cand["macro"] and ev["key"] == cand["key"] and ev["claim"] == cand["claim"]
                    and abs(cand["start"] - ev["start"]) <= timedelta(days=MERGE_WINDOW_DAYS)):
                ev["members"].append(cand)
                ev["suppliers"] |= cand["suppliers"]
                break
        else:
            clusters.append({"macro": cand["macro"], "key": cand["key"], "claim": cand["claim"], "start": cand["start"],
                             "suppliers": set(cand["suppliers"]), "effect": cand["effect"], "members": [cand]})
    return sorted(clusters, key=lambda ev: (ev["start"], ev["macro"], str(ev["key"]), ev["claim"]))


# ----------------------------------------------------------------------------- L2: event fields (5.2, 5.4)
by_id = record.set_index("record_id")
DIRECTIONAL = {"Tightening", "Easing"}
FIRST_HAND = {"Price", LEAD_TIME, "Availability"}


def build_events(clusters, week, as_of):
    """Event rows of one reporting week (all events of a run take the run's week, option B of 8.4)."""
    events, signals, audits = [], [], []
    iso_year, iso_week, _ = week.isocalendar()
    for number, cl in enumerate(clusters, start=1):
        ids = [rid for cand in cl["members"] for rid in cand["record_ids"]]
        members = by_id.loc[ids].reset_index().sort_values(["pub_datetime_utc", "record_id"])
        first_seen, last_seen = members.pub_datetime_utc.min(), members.pub_datetime_utc.max()
        event_id = f"EVT-{iso_year}W{iso_week:02d}-{number:04d}"
        earliest = members.iloc[0]
        by_signal = {sig: combine_effects(grp.market_effect) for sig, grp in members.groupby("signal_type")}
        effect = combine_effects(members.market_effect)
        magnitude = next((m for m in members.magnitude_text if none_if_nan(m)), None)
        if effect in DIRECTIONAL:
            strength = 1.0 if {s for s, e in by_signal.items() if e == effect} & FIRST_HAND else 0.6
        else:
            strength = 0.3
        strength = min(1.0, strength + (0.1 if magnitude else 0.0))
        source_count = members.source_name.nunique()
        corroboration = min(source_count, 3) / 3
        recency = math.exp(-max((as_of - first_seen).total_seconds() / 86400, 0) / 7)
        # An own Price (or Lead Time) record stating a size in that direction. Until 2026-11-10 this was a second
        # route to R2/R3 (section 5.3); it no longer decides an action and is kept in action_basis for information.
        sized = members[members.magnitude_text.notna()]
        seen_at = first_seen + timedelta(days=1) if earliest.date_precision == "day" else first_seen
        # Date shown on the page (section 7): a day-precision date as written, else the local date; a range when merged.
        local_day = lambda m: m.pub_datetime_utc.date() if m.date_precision == "day" else m.pub_datetime_utc.astimezone(c.REPORTING_TZ).date()
        days = sorted({local_day(m) for m in members.itertuples()})
        date_shown = days[0].isoformat() if len(days) == 1 else f"{days[0].isoformat()} to {days[-1].isoformat()}"
        subcategory, family = most_frequent(members.subcategory), most_frequent(members.product_family)
        events.append({
            "event_id": event_id, "event_summary": None,
            "macro_category": cl["macro"], "subcategory": subcategory, "product_family": family,
            # 2026-11-01 (5.2): upstream context marked; the family's lead-time table Sub Category carried, null if unlisted.
            "display_page": page_of(subcategory), "lead_time_table_subcategory": TAX.lead_time_table_subcategory.get(family),
            "suppliers": [n for n, _ in Counter(n for names in members.suppliers for n in names).most_common()],
            "signal_tags": list(dict.fromkeys(zip(members.signal_type, members.raw_direction))),
            "market_effect": effect,
            "driver_class": most_frequent(members.driver_class, ignore=(c.UNKNOWN_DRIVER,)) or c.UNKNOWN_DRIVER,
            "signal_type": cl["claim"][0], "timeframe": cl["claim"][2],
            "family_summary_id": family_summary_id(week, cl["macro"], cl["key"]),
            "first_seen_utc": first_seen, "last_seen_utc": last_seen, "week_start": week,
            "article_count": members.article_id.nunique(), "source_count": source_count,
            "member_record_ids": list(members.record_id), "representative_url": earliest.source_url, "date_shown": date_shown,
            "magnitude_text": magnitude, "signal_strength": round(strength, 2),
            "priority_score": round(0.40 * strength + 0.35 * corroboration + 0.25 * recency, 4),
            "sized_price_up_x": bool(((sized.signal_type == "Price") & (sized.market_effect == "Tightening")).any()),
            "sized_easing_x": bool((sized.signal_type.isin(["Price", LEAD_TIME]) & (sized.market_effect == "Easing")).any()),
        })
        audits.append({
            "event_id": event_id, "reporting_week": week_label(week), "record_count": len(members),
            "source_names": sorted(members.source_name.unique()), "article_ids": list(dict.fromkeys(members.article_id)),
            "late_articles": sorted(set(members[members.is_late].article_id)),
            "S": round(strength, 2), "C": round(corroboration, 4), "T": round(recency, 6), "as_of_utc": as_of.isoformat(),
            "new_72h": (as_of - seen_at) <= timedelta(hours=72),
        })
        for sig, eff in by_signal.items():
            # The signal's own timeframe (2026-10-29): Current when one of its records in the signal's
            # direction is Current, so R1 no longer borrows "now" from another signal of the event.
            grp = members[members.signal_type == sig]
            in_direction = grp[grp.market_effect == eff] if eff in DIRECTIONAL else grp
            signals.append({"event_id": event_id, "signal_type": sig, "market_effect": eff,
                            "timeframe": "Current" if (in_direction.timeframe == "Current").any() else "Forward",
                            "week_start": week, "macro_category": cl["macro"]})
    return pd.DataFrame(events), pd.DataFrame(signals), pd.DataFrame(audits)


# ----------------------------------------------------------------------------- L3: weekly category signal (6.2)
def vote(effects):
    """One product family's direction from its claims (decided 2026-10-29): Neutral claims aside, only tightening
    gives Tightening, only easing gives Easing, both give Mixed; only neutral claims give Neutral."""
    effects = set(effects) - {"Neutral"}
    if {"Tightening", "Easing"} <= effects:
        return "Mixed"
    return effects.pop() if effects else "Neutral"


def family_summary_id(week, macro, key):
    iso_year, iso_week, _ = week.isocalendar()
    return f"PFS-{iso_year}W{iso_week:02d}-" + re.sub(r"\W+", "_", f"{macro}-{key}").strip("_")


def family_rows(week, week_events):
    """Product_Family_Summary (new, 2026-10-29): one row per category x product family with claims this week; its vote
    now (Current claims) and its outlook (Forward claims). Actions are filled in after the action rules."""
    rows = []
    if not len(week_events):
        return pd.DataFrame(columns=FAMILY_COLUMNS)
    for (macro, fid), group in week_events.groupby(["macro_category", "family_summary_id"], sort=True):
        now, outlook = group[group.timeframe == "Current"], group[group.timeframe == "Forward"]
        subcategory, family = most_frequent(group.subcategory), most_frequent(group.product_family)
        rows.append({
            "family_summary_id": fid, "week_start": week, "macro_category": macro,
            "subcategory": subcategory, "product_family": family,
            "display_page": page_of(subcategory), "lead_time_table_subcategory": TAX.lead_time_table_subcategory.get(family),
            "event_count": len(group), "source_count": len({n for ids in group.member_record_ids for n in by_id.loc[ids].source_name}),
            "now_vote": vote(now.market_effect) if len(now) else None,
            "outlook_vote": vote(outlook.market_effect) if len(outlook) else None,
            **{f"now_{way.lower()}_events": int((now.market_effect == way).sum()) for way in ("Tightening", "Easing", "Neutral")},
            **{f"outlook_{way.lower()}_events": int((outlook.market_effect == way).sum()) for way in ("Tightening", "Easing", "Neutral")},
        })
    return pd.DataFrame(rows, columns=FAMILY_COLUMNS)


FAMILY_COLUMNS = ["family_summary_id", "week_start", "macro_category", "subcategory", "product_family", "event_count",
                  "source_count", "now_vote", "outlook_vote", "now_tightening_events", "now_easing_events",
                  "now_neutral_events", "outlook_tightening_events", "outlook_easing_events", "outlook_neutral_events",
                  "strongest_action", "top_event_id",
                  # Added 2026-11-01 (6.4), at the end: the sheet's earlier columns keep their place (7.1).
                  "display_page", "lead_time_table_subcategory"]


def subcategory_rows(week, fam):
    """Weekly lean of each subcategory from its families' votes now; the corroboration route of 5.3 reads it.
    Category families only (2026-11-01, 6.4): Foundry & Advanced Packaging gets no row; no action depends on it (U1)."""
    rows = []
    shown = fam[fam.now_vote.notna() & (fam.display_page == CATEGORY_PAGE)] if len(fam) else fam
    for (macro, sub), group in (shown.groupby(["macro_category", "subcategory"]) if len(shown) else []):
        votes = Counter(group.now_vote)
        net = votes["Tightening"] - votes["Easing"]
        rows.append({"macro_category": macro, "subcategory": sub, "week_start": week,
                     "tightening_families": votes["Tightening"], "easing_families": votes["Easing"],
                     "mixed_families": votes["Mixed"], "neutral_families": votes["Neutral"], "net_signal": net,
                     "lean": "Tightening" if net > 0 else "Easing" if net < 0 else "Balanced"})
    return pd.DataFrame(rows, columns=["macro_category", "subcategory", "week_start", "tightening_families", "easing_families",
                                       "mixed_families", "neutral_families", "net_signal", "lean"])


def weekly_rows(week, fam, history):
    """One row per category for the week; streaks continue from the cumulative history. From 2026-10-29 the counts are
    product families by their vote now (one vote per family per week), not events; the outlook is added alongside.
    From 2026-11-01 (6.2) only Category families count: upstream context does not tilt a category's counts, lean,
    streak or trend read (Semiconductors is the category concerned)."""
    rows = []
    for macro in MACROS:
        past = history[(history.macro_category == macro) & (history.week_start < week)].sort_values("week_start")
        past = past.to_dict("records")
        mine = fam[(fam.macro_category == macro) & (fam.display_page == CATEGORY_PAGE)] if len(fam) else fam
        counts = Counter(mine.now_vote.dropna()) if len(mine) else Counter()
        ahead = Counter(mine.outlook_vote.dropna()) if len(mine) else Counter()
        net = counts["Tightening"] - counts["Easing"]
        lean = "Tightening" if net > 0 else "Easing" if net < 0 else "Balanced"
        streak = 1
        while streak < len(past) + 1 and past[-streak]["lean"] == lean \
                and past[-streak]["week_start"] == week - timedelta(days=7 * streak):
            streak += 1
        column = {"Tightening": "tightening_events", "Easing": "easing_events"}.get(lean)
        series = [h[column] for h in past[len(past) - streak + 1:]] + [counts[lean]] if column else []
        building = bool(column) and streak >= 2 and all(a < b for a, b in zip(series, series[1:]))
        unit = "week" if streak == 1 else "weeks"
        # The corroboration rule's own measure (5.3), so the page's trend and the action reasons agree (2026-10-26).
        recent = [h["lean"] for h in past if h["week_start"] >= week - timedelta(days=7 * (LEAN_WEEKS_LOOKBACK - 1))] + [lean]
        last3 = "; ".join(f"{way.lower()} in {recent.count(way)} of the last {LEAN_WEEKS_LOOKBACK} weeks"
                          for way in ("Tightening", "Easing") if recent.count(way))
        if sum(counts.values()) == 0:
            read = "No current news this week"
        elif lean == "Balanced":
            read = "Balanced this week"
        elif streak == 1 and abs(net) <= 1:
            read = f"Mixed; {lean.lower()} slightly ahead"
        elif building:
            read = f"{lean} building for {streak} {unit}"
        else:
            read = f"Leaning {lean.lower()} for {streak} {unit}"
        read = f"{read}; {last3}" if last3 else read
        rows.append({"macro_category": macro, "week_start": week, "tightening_events": counts["Tightening"],
                     "easing_events": counts["Easing"], "neutral_events": counts["Neutral"], "mixed_events": counts["Mixed"],
                     "net_signal": net, "lean": lean, "streak_weeks": streak, "is_building": building, "trend_read": read,
                     # Added 2026-10-29 (columns may be added, section 7.1): families with news now, and the outlook.
                     "families_now": sum(counts.values()), "families_outlook": sum(ahead.values()),
                     "tightening_families_outlook": ahead["Tightening"], "easing_families_outlook": ahead["Easing"],
                     "mixed_families_outlook": ahead["Mixed"], "neutral_families_outlook": ahead["Neutral"]})
    return pd.DataFrame(rows)


# ----------------------------------------------------------------------------- L2: action rules (5.3), first match wins
STANCE = {"R2": "LOCK_PRICE", "R3": "SEEK_REDUCTION"}


def apply_actions(events, signals, sub_history):
    # Corroboration route of 5.3 (2026-10-29): the event's subcategory, not its whole category, leaned the same
    # way in 2 of the last 3 weeks, the event's own week included.
    lean_by_week = {(w.macro_category, w.subcategory, w.week_start): w.lean for w in sub_history.itertuples()}
    signal_effect = {(s.event_id, s.signal_type): s.market_effect for s in signals.itertuples()}
    signal_now = {(s.event_id, s.signal_type): s.timeframe == "Current" for s in signals.itertuples()}

    def supply_tightening_now(ev):
        """R1's timing (2026-10-29): Lead Time or Availability tightening, and that signal itself Current."""
        return any(signal_effect.get((ev.event_id, sig)) == "Tightening" and signal_now.get((ev.event_id, sig))
                   for sig in (LEAD_TIME, "Availability"))

    def price_rising_now(ev):
        return signal_effect.get((ev.event_id, "Price")) == "Tightening" and bool(signal_now.get((ev.event_id, "Price")))

    # R1's price route (2026-11-10): a price rising now leads to buying early only when the same subcategory also
    # shows supply tightening now in the same week (any Category-page claim on Lead Time or Availability, whatever
    # its own corroboration). It tells a shortage-driven rise from a cost pass-through; without it the rise stays R2.
    supply_tight_in = {(ev.macro_category, ev.subcategory, ev.week_start) for ev in events.itertuples()
                       if ev.display_page == CATEGORY_PAGE and supply_tightening_now(ev)}

    def subcategory_supply_tight(ev):
        return (ev.macro_category, ev.subcategory, ev.week_start) in supply_tight_in

    def lean_weeks(ev, way):
        return sum(lean_by_week.get((ev.macro_category, ev.subcategory, ev.week_start - timedelta(days=7 * k))) == way
                   for k in range(LEAN_WEEKS_LOOKBACK))

    def action_for(ev):
        # U1 (2026-11-01): upstream context is no news about a component a buyer purchases, so no buy or negotiate
        # advice is drawn from it; R1-R6 are not tried. action_basis is still written below.
        if ev.display_page == UPSTREAM_PAGE:
            return "NO_ACTION", "U1"
        on = lambda sig: signal_effect.get((ev.event_id, sig))
        corroborated = lambda way: ev.source_count >= 2 or lean_weeks(ev, way) >= LEAN_WEEKS_NEEDED
        if ((supply_tightening_now(ev) or (price_rising_now(ev) and subcategory_supply_tight(ev)))
                and corroborated("Tightening")):
            return "PROCURE_EARLY", "R1"
        # 2026-11-10: the stated-size route is removed (owner's decision); R2 and R3 need corroboration like R1.
        if on("Price") == "Tightening" and corroborated("Tightening"):
            return "NEGOTIATE", "R2"
        if "Easing" in (on("Price"), on(LEAD_TIME)) and corroborated("Easing"):
            return "NEGOTIATE", "R3"
        if ev.market_effect in ("Tightening", "Easing", "Mixed"):
            return "MONITOR", "R5"
        return "NO_ACTION", "R6"

    actions = [action_for(ev) for ev in events.itertuples()]
    events["recommended_action"] = [a for a, _ in actions]
    events["negotiate_stance"] = [STANCE.get(rule) for _, rule in actions]
    events["action_rule_id"] = [rule for _, rule in actions]
    events["action_reason"] = None       # Stage 7 (LLM) is not built
    def basis(ev):
        """What the rules saw (section 5.3), kept so the action can be explained in words (Stage 7)."""
        by_sig = {sig: eff for (eid, sig), eff in signal_effect.items() if eid == ev.event_id}
        return json.dumps({
            "tightening_signals": sorted(s for s, e in by_sig.items() if e in ("Tightening", "Mixed")),
            "easing_signals": sorted(s for s, e in by_sig.items() if e in ("Easing", "Mixed")),
            "happening_now": supply_tightening_now(ev), "price_rising_now": price_rising_now(ev),
            "supply_tightening_now_in_subcategory": subcategory_supply_tight(ev),
            "independent_sources": int(ev.source_count),
            "subcategory": ev.subcategory,
            "subcategory_weeks_tightening_of_last_3": lean_weeks(ev, "Tightening"),
            "subcategory_weeks_easing_of_last_3": lean_weeks(ev, "Easing"),
            "stated_size_of_price_rise": bool(ev.sized_price_up_x), "stated_size_of_easing": bool(ev.sized_easing_x),
        })

    lean_counts = pd.DataFrame({
        "event_id": events.event_id,
        "lean_weeks_tightening_of_3": [lean_weeks(e, "Tightening") for e in events.itertuples()],
        "lean_weeks_easing_of_3": [lean_weeks(e, "Easing") for e in events.itertuples()],
        "action_basis": [basis(e) for e in events.itertuples()],
    })
    return events, lean_counts


# ----------------------------------------------------------------------------- ranking within category (5.2, 7)
ACTION_WEIGHT = {"PROCURE_EARLY": 0, "NEGOTIATE": 1, "MONITOR": 2, "NO_ACTION": 3}


def rank_events(events, audits):
    """rank_in_category within the week (decided 2026-10-26): events with a direction (tightening, easing or mixed)
    before those with none; then priority_score; ties broken by action (buy early, negotiate, monitor, no action),
    more sources, more articles, a stated size. The top three are taken from different articles where possible.
    is_top_event marks the (at most) three events the category page shows: ranked 1-3 and with a direction.
    From 2026-11-01 the ranking runs within (display_page, category): upstream context events have an order of
    their own and are never top events (5.2)."""
    articles = dict(zip(audits.event_id, audits.article_ids)) if len(audits) else {}
    events = events.copy()
    events["_directional"] = events.market_effect.isin(["Tightening", "Easing", "Mixed"])
    events["_order"] = list(zip(~events._directional, -events.priority_score, events.recommended_action.map(ACTION_WEIGHT),
                                -events.source_count, -events.article_count, events.magnitude_text.isna(), events.event_id))
    ranked = []
    for (page, macro), group in events.groupby(["display_page", "macro_category"]):
        queue = group.sort_values("_order").event_id.tolist()
        directional = set(group.event_id[group._directional])
        chosen, used = [], set()
        while queue and len(chosen) < 3:
            # Prefer a directional event from articles not used yet, then any directional event, then the rest.
            fresh = [eid for eid in queue if eid in directional and not (set(articles.get(eid, [])) & used)]
            pick = fresh[0] if fresh else next((eid for eid in queue if eid in directional), queue[0])
            chosen.append(pick); queue.remove(pick); used |= set(articles.get(pick, []))
        for rank, eid in enumerate(chosen + queue, start=1):
            ranked.append((eid, rank))
    events["rank_in_category"] = events.event_id.map(dict(ranked))
    events["is_top_event"] = (events.rank_in_category <= 3) & events._directional & (events.display_page == CATEGORY_PAGE)
    return events.drop(columns=["_directional", "_order"]).sort_values("event_id").reset_index(drop=True)


# ----------------------------------------------------------------------------- cumulative history
CUM = DEST / "cumulative"
CUM.mkdir(exist_ok=True)
CUM_TABLES = ["record", "event", "event_record", "event_signal", "weekly_category_signal", "record_audit", "event_audit",
              "product_family_summary", "weekly_subcategory_signal", "weekly_coverage"]


def load_cumulative(name):
    path = CUM / f"{name}.csv"
    return pd.read_csv(path) if path.exists() else pd.DataFrame()


history = load_cumulative("weekly_category_signal")
if not len(history):
    history = pd.DataFrame(columns=["macro_category", "week_start", "lean", "tightening_events", "easing_events"])
else:
    history["week_start"] = pd.to_datetime(history.week_start).dt.date
    history = history[~history.week_start.isin(REPORT_WEEKS)]      # weeks rebuilt by this run are replaced
sub_history = load_cumulative("weekly_subcategory_signal")
if not len(sub_history):
    sub_history = pd.DataFrame(columns=["macro_category", "subcategory", "week_start", "lean"])
else:
    sub_history["week_start"] = pd.to_datetime(sub_history.week_start).dt.date
    sub_history = sub_history[~sub_history.week_start.isin(REPORT_WEEKS)]

# ----------------------------------------------------------------------------- one reporting week at a time
eligible = record[record.is_countable & record.pub_datetime_utc.notna() & ~waits & ~too_old]
record["reporting_week"] = record.week_start.map(lambda w: None if w is None else FIRST_WEEK if w < FIRST_WEEK else w)
record_audit["late_status"] = None
built = {name: [] for name in ("event", "event_signal", "event_audit", "weekly", "lean", "family", "subcategory")}
for week in REPORT_WEEKS:
    as_of = run_time(week)
    batch = eligible[eligible.week_start == week]
    if week == FIRST_WEEK:
        batch = pd.concat([batch, eligible[eligible.is_late]])       # late articles join the first week's run
    clusters = cluster(batch) if len(batch) else []
    # A late article is kept only when it merged with another article of the run (section 8.4).
    kept = [cl for cl in clusters
            if not (all(cand["late"] for cand in cl["members"]) and len({cand["article_id"] for cand in cl["members"]}) == 1)]
    events, signals, audits = build_events(kept, week, as_of)
    fam = family_rows(week, events)
    sub_rows = subcategory_rows(week, fam)
    sub_history = pd.concat([sub_history, sub_rows], ignore_index=True)
    week_rows = weekly_rows(week, fam, history)
    history = pd.concat([history, week_rows], ignore_index=True)
    if len(events):
        events, lean_counts = apply_actions(events, signals, sub_history)
        events = rank_events(events, audits)
        built["lean"].append(lean_counts)
        # The family's strongest action and its best-ranked event, once the rules have run.
        fam["strongest_action"] = fam["strongest_action"].astype(object)
        fam["top_event_id"] = fam["top_event_id"].astype(object)
        for i, row in fam.iterrows():
            mine = events[events.family_summary_id == row.family_summary_id]
            fam.at[i, "strongest_action"] = min(mine.recommended_action, key=ACTION_WEIGHT.get)
            fam.at[i, "top_event_id"] = mine.sort_values("rank_in_category").event_id.iloc[0]
    built["event"].append(events); built["event_signal"].append(signals)
    built["event_audit"].append(audits); built["weekly"].append(week_rows)
    built["family"].append(fam); built["subcategory"].append(sub_rows)

# A late article stays (all its records) when any of its records is in an event; otherwise all of it is dropped.
in_events = {rid for e in built["event"] for ids in (e.member_record_ids if len(e) else []) for rid in ids}
merged_articles = set(record.article_id[record.record_id.isin(in_events) & record.is_late])
late_ids = record.record_id[record.is_late]
record_audit.loc[record_audit.record_id.isin(late_ids), "late_status"] = [
    "LATE_MERGED" if a in merged_articles else "LATE_DROPPED"
    for a in record.set_index("record_id").loc[record_audit.record_id[record_audit.record_id.isin(late_ids)], "article_id"]]
record_audit.loc[record_audit.record_id.isin(record.record_id[too_old]), "late_status"] = "LATE_TOO_OLD"
record_audit.loc[record_audit.record_id.isin(record.record_id[waits]), "late_status"] = "WAITS_FOR_NEXT_RUN"
EVENT_COLUMNS = ["event_id", "event_summary", "macro_category", "subcategory", "product_family", "signal_type", "family_summary_id",
                 "suppliers", "signal_tags", "market_effect", "driver_class", "timeframe", "first_seen_utc",
                 "last_seen_utc", "week_start", "article_count", "source_count", "member_record_ids",
                 "representative_url", "magnitude_text", "signal_strength", "priority_score", "rank_in_category",
                 "recommended_action", "negotiate_stance", "action_rule_id", "action_reason", "is_top_event", "date_shown",
                 "display_page", "lead_time_table_subcategory"]      # added 2026-11-01 (5.2), at the end (7.1)
nonempty = lambda frames: [f for f in frames if len(f)]
event = pd.concat(nonempty(built["event"]), ignore_index=True) if nonempty(built["event"]) else pd.DataFrame(columns=EVENT_COLUMNS)
event_signal = pd.concat(nonempty(built["event_signal"]), ignore_index=True) if nonempty(built["event_signal"]) else pd.DataFrame()
event_audit = pd.concat(nonempty(built["event_audit"]), ignore_index=True) if nonempty(built["event_audit"]) else pd.DataFrame()
if nonempty(built["lean"]):
    event_audit = event_audit.merge(pd.concat(built["lean"]), on="event_id", how="left", validate="one_to_one")
weekly = pd.concat(built["weekly"], ignore_index=True)
# ----------------------------------------------------------------------------- coverage (section 6.5, 2026-10-29)
# How deep each week was collected, so a trend can be read against it. A run made by the scheduled pipeline (weekly
# package, section 8.5) collects every week the same way; a manual notebook run over several weeks (a backfill)
# does not: run 9c18b52b had 15, 9, 32 and 123 articles in W40-W43, because feeds reach back only so far.
COLLECTION_MODE = "scheduled" if (manifest.get("pipeline_phase") or manifest.get("reporting_week")) else "backfill"
CONCENTRATION_SHARE, CONCENTRATION_MIN_RECORDS = 0.40, 5
COVERAGE_NOTE = {"backfill": "Backfill: collected in one manual run at uneven depth; not comparable with other weeks",
                 "scheduled": ""}
article_week = {a.article_id: c.week_start(*c.parse_publication_date(a.publication_date)[0:2])
                for a in articles.itertuples()}
event_sources = {e.event_id: set(by_id.loc[e.member_record_ids].source_name) for e in event.itertuples()}


def concentration(recs, claims):
    """Largest source of the claims' records, its share of those records, and the share of claims resting on it alone."""
    if not len(recs):
        return None, None, None, False
    counts = recs.source_name.value_counts()
    top = counts.index[0]
    record_share = round(counts.iloc[0] / len(recs), 3)
    claim_share = round(sum(event_sources[e] == {top} for e in claims.event_id) / len(claims), 3) if len(claims) else None
    warn = len(recs) >= CONCENTRATION_MIN_RECORDS and max(record_share, claim_share or 0) > CONCENTRATION_SHARE
    return top, record_share, claim_share, bool(warn)


in_claims = by_id.loc[[rid for ids in event.member_record_ids for rid in ids]].reset_index() if len(event) else by_id.iloc[:0].reset_index()
in_claims["event_week"] = in_claims.record_id.map({rid: e.week_start for e in event.itertuples() for rid in e.member_record_ids})
cov_rows, extra = [], []
for week in REPORT_WEEKS:
    recs, claims = in_claims[in_claims.event_week == week], event[event.week_start == week]
    published = [a for a, w in article_week.items() if w == week]
    top, rshare, cshare, warn = concentration(recs, claims)
    cov_rows.append({
        "week_start": week, "collection_mode": COLLECTION_MODE, "coverage_note": COVERAGE_NOTE[COLLECTION_MODE],
        "articles_published": len(published), "articles_with_claims": recs.article_id.nunique(),
        "sources_with_claims": recs.source_name.nunique(), "claims": len(claims),
        "single_source_claims": int((claims.source_count == 1).sum()), "countable_records_in_claims": len(recs),
        "top_source": top, "top_source_record_share": rshare, "top_source_claim_share": cshare,
        "source_concentration_warning": warn, "run_id": manifest["run_id"]})
    for macro in MACROS:
        mr, mc = recs[recs.macro_category == macro], claims[claims.macro_category == macro]
        top, rshare, cshare, warn = concentration(mr, mc)
        extra.append({"macro_category": macro, "week_start": week, "articles_with_claims": mr.article_id.nunique(),
                      "sources_with_claims": mr.source_name.nunique(), "top_source": top,
                      "top_source_record_share": rshare, "top_source_claim_share": cshare,
                      "source_concentration_warning": warn, "collection_mode": COLLECTION_MODE,
                      "coverage_note": COVERAGE_NOTE[COLLECTION_MODE]})
weekly_coverage = pd.DataFrame(cov_rows)
weekly = weekly.merge(pd.DataFrame(extra), on=["macro_category", "week_start"], how="left")     # added columns (7.1)
for column in ("articles_with_claims", "sources_with_claims"):
    weekly[column] = weekly[column].fillna(0).astype(int)

product_family_summary = pd.concat(nonempty(built["family"]), ignore_index=True) if nonempty(built["family"]) else pd.DataFrame(columns=FAMILY_COLUMNS)
weekly_subcategory = pd.concat(nonempty(built["subcategory"]), ignore_index=True) if nonempty(built["subcategory"]) else pd.DataFrame(
    columns=["macro_category", "subcategory", "week_start", "lean"])
event = event[EVENT_COLUMNS]
event_record = pd.DataFrame([(e.event_id, rid) for e in event.itertuples() for rid in e.member_record_ids],
                            columns=["event_id", "record_id"])
# Records shown in the tables: everything of the run's weeks, minus dropped late articles and Monday articles that wait.
dropped_ids = set(record_audit.record_id[record_audit.late_status.isin(["LATE_DROPPED", "LATE_TOO_OLD", "WAITS_FOR_NEXT_RUN"])])
record_out = record[~record.record_id.isin(dropped_ids)].drop(columns=["is_late"])
record_out["is_late"] = record_out.record_id.isin(record.record_id[record.is_late])
# Records in an event take the event's week (option B); the rest keep their own reporting week.
event_week = {rid: wk for e in event.itertuples() for rid, wk in [(r, e.week_start) for r in e.member_record_ids]}
record_out["reporting_week"] = [event_week.get(rid, wk) for rid, wk in zip(record_out.record_id, record_out.reporting_week)]


# ----------------------------------------------------------------------------- validation (Appendix A sketch)
def make_enum(name, values):
    return Enum(name, {re.sub(r"\W+", "_", v).upper(): v for v in values}, type=str)


SignalType = make_enum("SignalType", c.SIGNAL_TYPES)
RawDirection = make_enum("RawDirection", ["Increasing", "Decreasing", "Stable", "Unknown"])
MacroCategory = make_enum("MacroCategory", list(MACROS) + [tx.UNMAPPED])
DriverClass = make_enum("DriverClass", c.DRIVER_CLASSES)
MarketEffect = make_enum("MarketEffect", ["Tightening", "Easing", "Neutral", "Mixed"])
Action = make_enum("Action", ["PROCURE_EARLY", "NEGOTIATE", "NOTIFY_CUSTOMER", "MONITOR", "NO_ACTION"])
Stance = make_enum("Stance", ["LOCK_PRICE", "SEEK_REDUCTION"])
DisplayPage = make_enum("DisplayPage", [CATEGORY_PAGE, UPSTREAM_PAGE])


class NormalizedRecord(BaseModel):
    record_id: str; article_id: str; chunk_id: str; article_title: str; source_url: str; evidence: str
    confidence: str; evidence_found: bool; raw_entity: str; raw_signal: str; raw_direction: RawDirection
    source_name: str; pub_datetime_utc: datetime; date_precision: str; week_start: date
    signal_type: SignalType; market_effect: MarketEffect; timeframe: str
    lifecycle_status: Optional[str] = None; product_family: Optional[str] = None; subcategory: Optional[str] = None
    macro_category: MacroCategory; supplier: Optional[str] = None; driver_class: DriverClass
    magnitude_text: Optional[str] = None; reference_period: Optional[str] = None; is_countable: bool
    suppliers: list[str] = []


class Event(BaseModel):
    event_id: str; macro_category: MacroCategory
    market_effect: MarketEffect; driver_class: DriverClass; timeframe: str
    first_seen_utc: datetime; last_seen_utc: datetime; week_start: date
    article_count: int = Field(ge=1); source_count: int = Field(ge=1); member_record_ids: list[str]
    representative_url: str; signal_strength: float = Field(ge=0, le=1); priority_score: float = Field(ge=0, le=1)
    rank_in_category: int = Field(ge=1); recommended_action: Action; negotiate_stance: Optional[Stance] = None
    action_rule_id: str; is_top_event: bool; date_shown: str
    display_page: DisplayPage; lead_time_table_subcategory: Optional[str] = None


class WeeklyCategorySignal(BaseModel):
    macro_category: MacroCategory; week_start: date
    tightening_events: int = Field(ge=0); easing_events: int = Field(ge=0)
    neutral_events: int = Field(ge=0); mixed_events: int = Field(ge=0)
    net_signal: int; lean: str; streak_weeks: int = Field(ge=1); is_building: bool; trend_read: str


def validate(frame, model):
    failures = Counter()
    for row in frame.to_dict("records"):
        clean = {k: (None if none_if_nan(v) is None or v is pd.NaT else v) for k, v in row.items()}
        try:
            model(**clean)
        except ValidationError as exc:
            failures[", ".join(sorted({str(err["loc"][0]) for err in exc.errors()}))] += 1
    return dict(failures)


validation = {"record": validate(record_out[record_out.pub_datetime_utc.notna()], NormalizedRecord),
              "event": validate(event, Event), "weekly_category_signal": validate(weekly, WeeklyCategorySignal)}
assert ((event.recommended_action == "NEGOTIATE") == event.negotiate_stance.notna()).all()
# U1 (2026-11-01): every upstream context event is NO_ACTION by U1, and never a top event.
assert (event.recommended_action[event.action_rule_id == "U1"] == "NO_ACTION").all()
assert ((event.display_page == UPSTREAM_PAGE) == (event.action_rule_id == "U1")).all()
assert not event.is_top_event[event.display_page == UPSTREAM_PAGE].any()
assert event.event_id.is_unique and event_record.record_id.is_unique


# ----------------------------------------------------------------------------- save: weekly folders + cumulative
def flat(frame):
    """CSV form: UTC timestamps as ISO 8601, lists joined with '; '."""
    out = frame.copy()
    for column in out.columns:
        if column.endswith("_utc"):
            out[column] = out[column].map(lambda v: v.strftime("%Y-%m-%dT%H:%M:%SZ") if hasattr(v, "strftime") and v is not pd.NaT else none_if_nan(v))
        elif column == "signal_tags":
            out[column] = out[column].map(lambda tags: "; ".join(f"{s} {d}" for s, d in tags))
        elif out[column].map(lambda v: isinstance(v, (list, set))).any():
            out[column] = out[column].map(lambda v: "; ".join(map(str, v)) if isinstance(v, (list, set)) else v)
    return out


audit_out = record_audit[record_audit.record_id.isin(record.record_id)]
tables = {"record": record_out, "event": event, "event_record": event_record, "event_signal": event_signal,
          "weekly_category_signal": weekly, "record_audit": audit_out, "event_audit": event_audit,
          "product_family_summary": product_family_summary, "weekly_subcategory_signal": weekly_subcategory,
          "weekly_coverage": weekly_coverage}
week_of = {"record": "reporting_week", "event": "week_start", "event_signal": "week_start",
           "weekly_category_signal": "week_start", "event_audit": "reporting_week",
           "product_family_summary": "week_start", "weekly_subcategory_signal": "week_start", "weekly_coverage": "week_start"}
event_weeks = dict(zip(event.event_id, event.week_start))
for week in REPORT_WEEKS:
    folder = DEST / "weekly" / week_label(week)
    folder.mkdir(parents=True, exist_ok=True)
    for name, frame in tables.items():
        if name == "event_record":
            part = frame[frame.event_id.map(event_weeks) == week]
        elif name == "record_audit":
            part = frame[frame.record_id.isin(record_out.record_id[record_out.reporting_week == week])
                         | (frame.late_status.isin(["LATE_DROPPED", "LATE_TOO_OLD"]) & (week == FIRST_WEEK))]
        elif name == "event_audit":
            part = frame[frame.reporting_week == week_label(week)] if len(frame) else frame
        else:
            part = frame[frame[week_of[name]] == week] if len(frame) else frame
        flat(part).to_csv(folder / f"{name}.csv", index=False)

# Cumulative tables (Power BI reads these): rows of the weeks rebuilt by this run are replaced.
labels = {week_label(w) for w in REPORT_WEEKS}
for name, frame in tables.items():
    old = load_cumulative(name)
    if len(old):
        if name in ("record", "event", "event_signal", "weekly_category_signal", "product_family_summary", "weekly_subcategory_signal",
                    "weekly_coverage"):
            column = week_of[name]
            old = old[~pd.to_datetime(old[column]).dt.date.isin(REPORT_WEEKS)]
        elif name == "event_audit":
            old = old[~old.reporting_week.isin(labels)]
        elif name == "event_record":
            old = old[~old.event_id.str[4:11].isin({l.replace("-", "") for l in labels})]
        elif name == "record_audit":
            old = old[~old.record_id.isin(frame.record_id) & ~old.run_id.isin(frame.run_id)]
    pd.concat([old, flat(frame)], ignore_index=True).to_csv(CUM / f"{name}.csv", index=False)

summary = {
    "run_id": manifest["run_id"], "schema_version": SCHEMA, "publication_window": [d.isoformat() for d in WINDOW],
    "reporting_weeks": [week_label(w) for w in REPORT_WEEKS], "keyword_master": KEYWORD_MASTER.name,
    "records": len(record), "records_in_tables": len(record_out), "countable": int(record_out.is_countable.sum()),
    "late": dict(Counter(record_audit.late_status.dropna())),
    "not_counted": dict(Counter(audit_out.not_counted_because[audit_out.not_counted_because != ""])),
    "events": len(event), "events_by_week": {week_label(w): int((event.week_start == w).sum()) for w in REPORT_WEEKS},
    "events_by_category": dict(Counter(event.macro_category)), "events_by_display_page": dict(Counter(event.display_page)),
    "actions": dict(Counter(event.recommended_action)),
    "validation_failures": validation,
}
json.dump(summary, open(DEST / "build_summary.json", "w"), indent=2, default=str)
print(json.dumps(summary, indent=2, default=str))
