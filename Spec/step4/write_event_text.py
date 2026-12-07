"""Stages 6 and 7 of Data Contract v1.4: the LLM-written text of the event and category_summary tables.

Usage:
  python write_event_text.py <output folder of build_tables.py> [--weeks 2026-W41,2026-W42] [--dry-run] [--model NAME]

Writes, for every reporting week in <output folder>/weekly/ (or the weeks given):
  - event.csv: event_summary (at most 40 words: the facts the recommended action rests on) and action_reason
    (1-2 sentences: which rule conditions those facts meet). The event table has no title (removed 2026-10-26);
  - category_summary.csv: one row per category with events that week (section 6.3, weekly window);
  - the same rows in <output folder>/cumulative/ (rows of the rebuilt weeks are replaced);
  - <output folder>/llm_text_usage_log.csv: one row per API request (section 3.4: its own stage);
  - <output folder>/llm_text_checks.csv: rule checks on every text (length, numbers not found in the inputs).
Run it after build_tables.py; rebuilding a week with build_tables.py clears that week's text, so run this again.

The API key is read from the OPENAI_API_KEY environment variable and is never written anywhere.
--dry-run builds the prompts, counts tokens and writes them to <output folder>/llm_text_prompts/ without calling the API.
"""
import argparse
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

import pandas as pd
from pydantic import BaseModel, Field

EVENTS_PER_REQUEST = 8
MAX_EVIDENCE_PER_EVENT = 8           # distinct evidence passages sent for one event
MAX_EVIDENCE_CHARS = 2400
SUMMARY_MAX_WORDS = 40               # rule 5.2 (raised from 30 on 2026-10-26)
CATEGORY_SUMMARY_MAX_WORDS = 80
CATEGORY_TOP_EVENTS = 15             # events of a category sent for its weekly summary (top three first, by rank)
DEFAULT_MODEL = os.environ.get("OPENAI_MODEL", "gpt-5.6-luna")


# ----------------------------------------------------------------------------- output schemas
class EventText(BaseModel):
    event_id: str = Field(description="The event_id given in the input, unchanged.")
    event_summary: str = Field(description="At most 40 words: the facts the recommended action rests on, from the input only.")
    action_reason: str = Field(description="One or two sentences: which conditions of the action rule these facts meet.")


class EventTextBatch(BaseModel):
    events: List[EventText]


class CategorySummary(BaseModel):
    macro_category: str = Field(description="The category given in the input, unchanged.")
    summary_text: str = Field(description="At most 80 words summarising the category's events of the week.")


EVENT_PROMPT = """You write short, factual text for a procurement dashboard about electronic-component supply.
For every event in the input, return event_summary and action_reason. Write plain English for a buyer:
never use field names, codes or labels from the input (no "market_effect", "source_count", "magnitude",
"timeframe", "Tightening", "Availability Decreasing", "R1", "U1", "PROCURE_EARLY", "LOCK_PRICE" and the like).

event_summary (at most 40 words) states the facts the recommended action rests on, so that a reader of the
summary alone can see why that action follows:
- which component, and what is changing: lead time, availability, price or capacity, and in which direction;
- whether it is happening now or expected, and when;
- any size of the change, always with what it measures, its unit and its period (for example "lead times of
  up to 52 weeks for SSDs", "DRAM contract prices expected to rise 10-15% in 4Q26");
- how many independent sources report it, when there is more than one.
Only facts about this event: do not mention the product group's trend over past weeks (that belongs in
action_reason). Use only the facts and evidence in the input.

action_reason (one or two sentences) explains which conditions of the action rule the summarised facts meet,
in plain words. The rules (first match wins):
- No action, upstream context: the input marks the event "upstream_context": true (foundry services, process
  nodes, wafers, advanced packaging). It is background on the supply chain upstream of the components a buyer
  purchases, so no purchasing action follows from it. Say exactly that in plain words, for example "This is
  upstream background on foundry capacity, not news about a purchased component, so no buying action follows."
  Do not name a rule or code.
- Buy early (procure early): lead time is lengthening or availability is falling NOW; or prices are rising NOW
  (action_basis "price_rising_now") while the same product group also shows supply tightening now
  ("supply_tightening_now_in_subcategory": other news of the week reports longer lead times or lower availability
  in that group). Either way it must be confirmed, by at least two independent sources or because the product
  group (the subcategory named in action_basis, for example Volatile Memory) has been tightening in at least 2 of
  the last 3 weeks.
- Negotiate to lock prices: prices are expected to rise, or are rising now without supply tightening in the product
  group; confirmed by two or more sources or by the product group tightening in 2 of the last 3 weeks. A stated
  size of the increase is not a condition (the stated_size fields of action_basis are information only).
- Negotiate for a reduction: prices or lead times are easing, confirmed in the same two ways (easing).
- Monitor: the market is moving but the conditions above are not met (say which one is missing, for example
  only one source and no lasting trend in the product group, a forecast rather than a current change, or a change in
  capacity rather than in lead time, availability or price).
- No action: no change that tightens or eases supply (for example new capacity planned for the future).
Use action_basis to see which conditions were met. Do not change or question the action.

Every number you write must say what it counts or measures, with its unit and, if given, its period; never a
bare number or percentage. Copy numbers exactly from the input. Return one object per input event, with its
event_id unchanged. Write in English.
"""

CATEGORY_PROMPT = """You write the weekly summary card of one component category for a procurement dashboard.
On the same page the reader sees the week's count of tightening and easing events and the top three events
(each with its summary, effect, action and reason). Your card is the synthesis of the week's event summaries
that ties these together. In three or four sentences and at most 80 words:
1. State the overall direction of supply this week, consistent with the counts given (for example "12 of 16
   events point to tighter supply") and with the trend given.
2. Name the common threads across the event summaries: what is changing (lead times, availability, prices,
   capacity) and for which components and suppliers. Group; do not list every event.
3. Point to what the top events add and the actions they lead to, in plain words.
Events marked "upstream_context": true are upstream supply news (foundry capacity, process nodes, wafers,
advanced packaging). They are not in the counts and carry no buyer action: you may mention them as background,
but they must not decide the overall direction in point 1.
Use at most three numbers, each with what it measures, its unit and period. Plain English for a buyer, no field
names or codes. Use only the input; do not add facts or numbers.
"""


# ----------------------------------------------------------------------------- inputs
def split_list(value):
    return [v.strip() for v in str(value).split(";") if v.strip()] if isinstance(value, str) else []


UNIT_WORDS = {"percent": "%", "usd": "US dollars", "weeks": "weeks", "units": "units", "times": "times"}


def record_facts(members):
    """One line per distinct member fact, so every number arrives with what it measures."""
    facts = []
    for m in members.itertuples():
        size = None
        if not pd.isna(getattr(m, "magnitude_value", float("nan"))):
            unit = UNIT_WORDS.get(getattr(m, "magnitude_unit", None), getattr(m, "magnitude_unit", "") or "")
            counted = getattr(m, "magnitude_counted", None)
            if unit == "units" and isinstance(counted, str) and counted:
                unit = counted                          # 03B-v5: what a count counts ("wafers per month")
            value = f"{m.magnitude_value:,.15g}"        # 3,000,000, never 3e+06
            low, high = getattr(m, "magnitude_low", float("nan")), getattr(m, "magnitude_high", float("nan"))
            if not pd.isna(low) and not pd.isna(high) and low != high:
                value = f"{low:,.15g}-{high:,.15g}"     # 03B-v7: both ends of a range ("14-18 weeks")
            size = f"{value}{unit}" if unit == "%" else f"{value} {unit}".strip()
            reached = getattr(m, "magnitude_to", float("nan"))
            if not pd.isna(reached):                    # 03B-v7, rule 34: the level reached by a change from A to B
                size = f"{size} (to {reached:,.15g}{unit if unit == '%' else ' ' + unit})".strip()
        facts.append({
            "component": m.raw_entity, "what_changes": m.signal_type, "direction": m.raw_direction,
            "now_or_expected": "now" if m.timeframe == "Current" else "expected",
            "size_of_change": size, "period": None if pd.isna(m.reference_period) else m.reference_period,
            "compared_with": None if pd.isna(getattr(m, "comparison_base", None)) else m.comparison_base,
            "suppliers": split_list(getattr(m, "suppliers", None)) or ([m.supplier] if isinstance(m.supplier, str) else []),
            "source": m.source_name,
        })
    unique = []
    for f in facts:
        if f not in unique:
            unique.append(f)
    return unique[:12]


def event_payload(event, records_by_event, basis_by_event):
    members = records_by_event.get(event.event_id, pd.DataFrame())
    evidence, used = [], 0
    for text in dict.fromkeys(members.evidence if len(members) else []):
        text = " ".join(str(text).split())
        if len(evidence) >= MAX_EVIDENCE_PER_EVENT or used + len(text) > MAX_EVIDENCE_CHARS:
            break
        evidence.append(text)
        used += len(text)
    upstream = getattr(event, "display_page", None) == "Upstream context"      # 2026-11-01 (5.3, rule U1)
    action_words = {"PROCURE_EARLY": "buy early (procure early)", "MONITOR": "monitor",
                    "NO_ACTION": "no action (upstream context)" if upstream else "no action",
                    "NEGOTIATE": "negotiate to lock prices" if event.negotiate_stance == "LOCK_PRICE" else "negotiate for a reduction"}
    return {
        "event_id": event.event_id, "category": event.macro_category, "component_family": event.product_family,
        "upstream_context": bool(upstream),
        "suppliers": split_list(event.suppliers), "overall_direction": event.market_effect,
        "independent_sources": int(event.source_count), "articles": int(event.article_count),
        "recommended_action": action_words.get(event.recommended_action, event.recommended_action),
        "action_basis": basis_by_event.get(event.event_id, {}),
        "facts": record_facts(members), "evidence": evidence,
    }


def numbers_in(text):
    """Numbers in a text, with thousands separators dropped ("50,000" and "50000" are the same number)."""
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", str(text))
    return set(re.findall(r"\d+(?:\.\d+)?", text))


def check_text(kind, key, text, source_text, max_words=None, max_chars=None):
    """Rule checks recorded for review; a failed check does not stop the run."""
    problems = []
    if not text or not str(text).strip():
        problems.append("empty")
    if max_words and len(str(text).split()) > max_words:
        problems.append(f"over {max_words} words")
    if max_chars and len(str(text)) > max_chars:
        problems.append(f"over {max_chars} characters")
    unknown = numbers_in(text) - numbers_in(source_text)
    codes = re.findall(r"\b[a-z]+_[a-z_]+\b|\b[A-Z]{3,}_[A-Z_]+\b|\bR[1-6]\b|\bU1\b|\bmagnitude\b", str(text))
    if codes:
        problems.append("field names or codes: " + ", ".join(sorted(set(codes))))
    if unknown:
        problems.append("numbers not in the input: " + ", ".join(sorted(unknown)))
    return {"kind": kind, "key": key, "result": "PASS" if not problems else "CHECK", "problems": "; ".join(problems)}


# ----------------------------------------------------------------------------- API
class Writer:
    def __init__(self, model, dry_run, prompt_dir):
        self.model, self.dry_run, self.prompt_dir = model, dry_run, prompt_dir
        self.usage = []
        self.client = None
        if not dry_run:
            from openai import OpenAI
            if not os.environ.get("OPENAI_API_KEY"):
                raise SystemExit("OPENAI_API_KEY is not set. Set it in the environment (never in a file of this project).")
            self.client = OpenAI()
        try:
            import tiktoken
            self.encoder = tiktoken.get_encoding("o200k_base")
        except Exception:
            self.encoder = None

    def tokens(self, text):
        return len(self.encoder.encode(text)) if self.encoder else len(text) // 4

    def call(self, system, user, schema, stage, label):
        if self.dry_run:
            self.prompt_dir.mkdir(parents=True, exist_ok=True)
            (self.prompt_dir / f"{label}.txt").write_text(system + "\n\n" + user, encoding="utf-8")
            self.usage.append({"stage": stage, "usage_label": label, "estimated_input_tokens": self.tokens(system + user)})
            return None
        response = self.client.responses.parse(model=self.model, text_format=schema,
                                               input=[{"role": "system", "content": system}, {"role": "user", "content": user}])
        usage = response.usage
        self.usage.append({
            "stage": stage, "usage_label": label, "attempt_number": 1, "model_name": response.model,
            "input_tokens": usage.input_tokens,
            "cached_input_tokens": getattr(getattr(usage, "input_tokens_details", None), "cached_tokens", 0) or 0,
            "output_tokens": usage.output_tokens,
            "reasoning_tokens": getattr(getattr(usage, "output_tokens_details", None), "reasoning_tokens", 0) or 0,
            "total_tokens": usage.total_tokens, "response_id": response.id,
            "logged_at": datetime.now(timezone.utc).isoformat(),
        })
        if response.output_parsed is None:
            raise ValueError(f"{label}: no parsed output")
        return response.output_parsed


# ----------------------------------------------------------------------------- one week
def write_week(folder, writer, checks):
    event = pd.read_csv(folder / "event.csv", dtype={"event_summary": object, "action_reason": object})
    if event.empty:
        return event, pd.DataFrame()
    records = pd.read_csv(folder / "record.csv")
    links = pd.read_csv(folder / "event_record.csv").merge(records, on="record_id", how="left")
    by_event = {eid: grp for eid, grp in links.groupby("event_id")}
    audit_path = folder / "event_audit.csv"
    audits = pd.read_csv(audit_path) if audit_path.exists() else pd.DataFrame(columns=["event_id"])
    basis_by_event = {a.event_id: json.loads(a.action_basis) for a in audits.itertuples()
                      if "action_basis" in audits.columns and isinstance(a.action_basis, str)}
    week = folder.name
    payloads = [event_payload(e, by_event, basis_by_event) for e in event.itertuples()]
    texts = {}
    for start in range(0, len(payloads), EVENTS_PER_REQUEST):
        batch = payloads[start:start + EVENTS_PER_REQUEST]
        result = writer.call(EVENT_PROMPT, json.dumps({"events": batch}, ensure_ascii=False, indent=1),
                             EventTextBatch, "stage6_7_event_text", f"{week}_events_{start // EVENTS_PER_REQUEST + 1:02d}")
        if result is None:
            continue
        returned = {t.event_id: t for t in result.events}
        missing = {p["event_id"] for p in batch} - set(returned)
        if missing:
            raise ValueError(f"{week}: no text returned for {sorted(missing)}")
        texts.update(returned)
    source_of = {p["event_id"]: json.dumps(p, ensure_ascii=False) for p in payloads}
    if texts:
        for i, e in enumerate(event.itertuples()):
            t = texts[e.event_id]
            event.at[i, "event_summary"] = t.event_summary.strip()
            event.at[i, "action_reason"] = t.action_reason.strip()
            checks.append(check_text("event_summary", e.event_id, t.event_summary, source_of[e.event_id], max_words=SUMMARY_MAX_WORDS))
            checks.append(check_text("action_reason", e.event_id, t.action_reason, source_of[e.event_id]))
        event.to_csv(folder / "event.csv", index=False)

    # Weekly category summary (section 6.3): one row per category that has events this week. It is written
    # from the week's event summaries, with the counts and the top three events the dashboard page shows.
    weekly_path = folder / "weekly_category_signal.csv"
    weekly = pd.read_csv(weekly_path) if weekly_path.exists() else pd.DataFrame(columns=["macro_category"])
    rows = []
    for macro, group in event.groupby("macro_category"):
        # Category events first, then upstream context (ranked apart since 2026-11-01), each in rank order.
        upstream = group.display_page.eq("Upstream context") if "display_page" in group.columns else pd.Series(False, index=group.index)
        ranked = group.assign(_upstream=upstream.values).sort_values(["_upstream", "rank_in_category"]).drop(columns="_upstream")
        top = ranked.head(CATEGORY_TOP_EVENTS)
        sources = set()
        for e in group.itertuples():
            members = by_event.get(e.event_id)
            if members is not None:
                sources |= set(members.source_name.dropna())
        tally = weekly[weekly.macro_category == macro]
        tally = tally.iloc[0] if len(tally) else None
        action_words = {"PROCURE_EARLY": "buy early", "NEGOTIATE": "negotiate", "MONITOR": "monitor", "NO_ACTION": "no action"}
        describe = lambda e: {"component_family": e.product_family,
                              "summary": None if pd.isna(e.event_summary) else e.event_summary,
                              "effect_on_supply": {"Tightening": "tighter", "Easing": "easier", "Mixed": "mixed",
                                                   "Neutral": "no change"}.get(e.market_effect, e.market_effect),
                              "action": action_words.get(e.recommended_action, e.recommended_action),
                              # 2026-11-01 (6.3): upstream context stays in the input, marked, but not in the counts.
                              "upstream_context": bool(getattr(e, "display_page", None) == "Upstream context")}
        payload = {
            "category": macro, "reporting_week": week, "events_this_week": len(group),
            # From 2026-10-29 the weekly counts are product families by their direction now (one vote per family),
            # with the outlook (forecasts) counted separately.
            "counts": None if tally is None else {
                "product_families_tighter_now": int(tally.tightening_events),
                "product_families_easier_now": int(tally.easing_events),
                "product_families_no_change_now": int(tally.neutral_events),
                "product_families_mixed_now": int(tally.mixed_events),
                "product_families_expected_tighter": int(getattr(tally, "tightening_families_outlook", 0) or 0),
                "product_families_expected_easier": int(getattr(tally, "easing_families_outlook", 0) or 0),
                "trend": tally.trend_read},
            "top_events": [dict(describe(e), reason=None if pd.isna(e.action_reason) else e.action_reason)
                           for e in ranked[ranked.is_top_event.astype(bool)].itertuples()],
            "other_events": [describe(e) for e in top[~top.is_top_event.astype(bool)].itertuples()],
        }
        result = writer.call(CATEGORY_PROMPT, json.dumps(payload, ensure_ascii=False, indent=1), CategorySummary,
                             "stage6_category_summary", f"{week}_category_{re.sub(r'\\W+', '_', macro)}")
        if result is None:
            continue
        checks.append(check_text("category_summary", f"{week} {macro}", result.summary_text, json.dumps(payload, ensure_ascii=False),
                                 max_words=CATEGORY_SUMMARY_MAX_WORDS))
        rows.append({"macro_category": macro, "week_start": group.week_start.iloc[0], "summary_text": result.summary_text.strip(),
                     "event_count": len(group), "source_count": len(sources),
                     "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "model_name": writer.model})
    summary = pd.DataFrame(rows, columns=["macro_category", "week_start", "summary_text", "event_count", "source_count",
                                          "generated_at", "model_name"])
    if rows:
        summary.to_csv(folder / "category_summary.csv", index=False)
    return event, summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root")
    parser.add_argument("--weeks", default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    args = parser.parse_args()
    root = Path(args.root)
    weeks = sorted(p.name for p in (root / "weekly").iterdir() if p.is_dir()) if not args.weeks else args.weeks.split(",")
    writer = Writer(args.model, args.dry_run, root / "llm_text_prompts")
    checks, events, summaries = [], [], []
    for week in weeks:
        event, summary = write_week(root / "weekly" / week, writer, checks)
        events.append(event)
        summaries.append(summary)
        print(f"{week}: {len(event)} events, {len(summary)} category summaries")

    if args.dry_run:
        usage = pd.DataFrame(writer.usage)
        print(f"Dry run: {len(usage)} requests, about {usage.estimated_input_tokens.sum():,} input tokens "
              f"(prompts in {root / 'llm_text_prompts'}); no API call made.")
        return

    # Cumulative tables: replace the rows of the weeks written now.
    cum = root / "cumulative"
    written = pd.concat([e for e in events if len(e)], ignore_index=True)
    old = pd.read_csv(cum / "event.csv", dtype={"event_summary": object, "action_reason": object})
    old = old[~old.event_id.isin(written.event_id)]
    pd.concat([old, written], ignore_index=True).sort_values("event_id").to_csv(cum / "event.csv", index=False)
    new_summary = pd.concat([s for s in summaries if len(s)], ignore_index=True) if any(len(s) for s in summaries) else pd.DataFrame()
    path = cum / "category_summary.csv"
    if path.exists() and len(new_summary):
        old = pd.read_csv(path)
        old = old[~old.week_start.isin(new_summary.week_start)]
        new_summary = pd.concat([old, new_summary], ignore_index=True)
    if len(new_summary):
        new_summary.sort_values(["week_start", "macro_category"]).to_csv(path, index=False)
    for name, rows in (("llm_text_usage_log.csv", writer.usage), ("llm_text_checks.csv", checks)):
        frame = pd.DataFrame(rows)
        target = root / name
        if target.exists():
            frame = pd.concat([pd.read_csv(target), frame], ignore_index=True)
        frame.to_csv(target, index=False)
    usage = pd.DataFrame(writer.usage)
    flagged = sum(c["result"] != "PASS" for c in checks)
    print(f"{len(usage)} requests, {int(usage.total_tokens.sum()):,} tokens; {flagged} of {len(checks)} texts flagged for review")


if __name__ == "__main__":
    main()
