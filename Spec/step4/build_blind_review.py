"""Blind review of recommended actions: a buyer judges selected events without seeing the system's action.

Usage:
  python build_blind_review.py <tables folder> <output folder> EVT-... EVT-... (event_ids, in any order)
  python build_blind_review.py --compare <answer key .xlsx> <returned review .xlsx> <output .xlsx>

The first form writes two workbooks:
  - <output>/Action_Blind_Review.xlsx: for the reviewer. Instructions, one sheet with the cases (facts,
    evidence and links; no action, no action reason, no category summary) and answer columns with drop-downs.
  - <output>/Action_Blind_Review_ANSWER_KEY_internal.xlsx: for the project only. Case number -> event_id,
    the system's action, rule, stance, reason and the conditions the rule saw.
Cases are numbered in a shuffled order (fixed seed) so the case number does not hint at the action.
The second form reads the returned review and the key and writes a comparison workbook.
"""
import json
import random
import sys
from pathlib import Path

import pandas as pd
from openpyxl import load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

ACTIONS = ["Buy early", "Negotiate - lock price", "Negotiate - seek reduction", "Notify customer",
           "Last-time buy / find alternative", "Monitor", "No action", "Other (explain)"]
SYSTEM_TO_CHOICE = {("PROCURE_EARLY", None): "Buy early", ("NEGOTIATE", "LOCK_PRICE"): "Negotiate - lock price",
                    ("NEGOTIATE", "SEEK_REDUCTION"): "Negotiate - seek reduction", ("MONITOR", None): "Monitor",
                    ("NO_ACTION", None): "No action", ("NOTIFY_CUSTOMER", None): "Notify customer"}
SIGNAL_WORDS = {("Price", "Increasing"): "price rising", ("Price", "Decreasing"): "price falling",
                ("Lead Time", "Increasing"): "lead time lengthening", ("Lead Time", "Decreasing"): "lead time shortening",
                ("Availability", "Decreasing"): "availability falling", ("Availability", "Increasing"): "availability improving",
                ("Capacity", "Increasing"): "capacity increasing", ("Capacity", "Decreasing"): "capacity decreasing",
                ("Lifecycle", "Decreasing"): "end of life / phase-out", ("Lifecycle", "Stable"): "remains in production"}
HEADER_FILL = PatternFill("solid", fgColor="1F4E79")
ANSWER_FILL = PatternFill("solid", fgColor="FFF2CC")


def plain_signals(tags):
    out = []
    for tag in str(tags).split(";"):
        parts = tag.strip().rsplit(" ", 1)
        if len(parts) == 2:
            out.append(SIGNAL_WORDS.get((parts[0], parts[1]), f"{parts[0].lower()} {parts[1].lower()}"))
    return "; ".join(dict.fromkeys(out))


def facts_text(members):
    lines = []
    for m in members.itertuples():
        size = ""
        if not pd.isna(m.magnitude_value):
            unit = {"percent": "%", "usd": " US dollars", "weeks": " weeks", "units": " units"}.get(m.magnitude_unit, "")
            size = f", size {m.magnitude_value:g}{unit}"
        period = "" if pd.isna(m.reference_period) else f", period {m.reference_period}"
        when = "now" if m.timeframe == "Current" else "expected"
        line = f"{m.raw_entity}: {SIGNAL_WORDS.get((m.signal_type, m.raw_direction), m.signal_type + ' ' + m.raw_direction)} ({when}{size}{period})"
        if line not in lines:
            lines.append(line)
    return "\n".join(f"- {l}" for l in lines[:8])


def style(ws, widths, answer_cols=()):
    ws.freeze_panes = "B2"
    for idx in range(1, ws.max_column + 1):
        head = ws.cell(1, idx)
        head.font = Font(bold=True, color="FFFFFF")
        head.fill = HEADER_FILL
        head.alignment = Alignment(wrap_text=True, vertical="top")
        ws.column_dimensions[get_column_letter(idx)].width = widths.get(head.value, 18)
        for row in range(2, ws.max_row + 1):
            cell = ws.cell(row, idx)
            cell.alignment = Alignment(wrap_text=True, vertical="top")
            if head.value in answer_cols:
                cell.fill = ANSWER_FILL


def build(tables, out, event_ids):
    cum = tables / "cumulative"
    event = pd.read_csv(cum / "event.csv")
    audit = pd.read_csv(cum / "event_audit.csv")
    record = pd.read_csv(cum / "record.csv")
    links = pd.read_csv(cum / "event_record.csv").merge(record, on="record_id", how="left")
    weekly = pd.read_csv(cum / "weekly_category_signal.csv")
    chosen = event[event.event_id.isin(event_ids)].merge(audit[["event_id", "action_basis", "source_names"]], on="event_id")
    missing = set(event_ids) - set(chosen.event_id)
    if missing:
        raise SystemExit(f"Unknown event_id: {sorted(missing)}")
    order = list(event_ids)
    random.Random(20261027).shuffle(order)
    cases, key = [], []
    for number, eid in enumerate(order, start=1):
        e = chosen[chosen.event_id == eid].iloc[0]
        members = links[links.event_id == eid].sort_values("pub_datetime_utc")
        week = weekly[(weekly.week_start == e.week_start) & (weekly.macro_category == e.macro_category)].iloc[0]
        basis = json.loads(e.action_basis)
        evidence = members.drop_duplicates("evidence").head(3)
        cases.append({
            "Case": number,
            "Week (Mon-Sun)": e.week_start,
            "Date(s) reported": e.date_shown,
            "Category": e.macro_category,
            "Component": e.product_family,
            "Suppliers named": "" if pd.isna(e.suppliers) else e.suppliers,
            "What is changing": plain_signals(e.signal_tags),
            "Facts reported": facts_text(members),
            "Summary": e.event_summary,
            "Independent sources": f"{int(e.source_count)}: {e.source_names}",
            "Category this week": (f"{int(week.tightening_events)} events point to tighter supply, "
                                   f"{int(week.easing_events)} to easier supply. Trend: {week.trend_read}"),
            "Evidence (quotes)": "\n\n".join(f"\"{x.evidence}\" ({x.source_name})" for x in evidence.itertuples()),
            "Links": "\n".join(dict.fromkeys(members.source_url)),
            "Your action": "", "If negotiate: what would you ask for?": "", "How confident are you?": "",
            "What drove your decision?": "", "What information was missing or misleading?": "",
        })
        stance = None if pd.isna(e.negotiate_stance) else e.negotiate_stance
        key.append({
            "Case": number, "event_id": eid, "System action": SYSTEM_TO_CHOICE.get((e.recommended_action, stance), e.recommended_action),
            "Rule": e.action_rule_id, "Action reason (system)": e.action_reason,
            "Independent sources": int(basis["independent_sources"]), "Happening now": basis["happening_now"],
            # Subcategory from 2026-10-29 (rule 5.3); category in older builds.
            "Weeks leaning tightening (of last 3)": basis.get("subcategory_weeks_tightening_of_last_3", basis.get("category_weeks_tightening_of_last_3")),
            "Weeks leaning easing (of last 3)": basis.get("subcategory_weeks_easing_of_last_3", basis.get("category_weeks_easing_of_last_3")),
            "Stated size of price rise": basis["stated_size_of_price_rise"],
            "Why this case was chosen": "",
        })

    out.mkdir(parents=True, exist_ok=True)
    review_path = out / "Action_Blind_Review.xlsx"
    instructions = pd.DataFrame({"Instructions": [
        "Thank you for reviewing these 10 supply events. They come from the pilot run of 2026-09-28 to 2026-10-25.",
        "For each case, read the facts, summary and evidence (links open the source articles), then decide what a buyer at the client should do.",
        "Fill in the yellow columns on the 'Cases' sheet. 'Your action' has a drop-down list; choose 'Other (explain)' if none fits.",
        "Actions: Buy early = place orders ahead of need; Negotiate - lock price = push back on or lock current pricing; "
        "Negotiate - seek reduction = use easing to ask for lower prices or shorter lead times; Notify customer = tell the "
        "customer about a supply risk; Last-time buy / find alternative = respond to an end-of-life notice; Monitor = watch, "
        "no purchasing change yet; No action = not relevant to purchasing.",
        "Please judge each case on its own, as you would in practice. There are no right answers: we compare your choices "
        "with the system's rules to calibrate them.",
        "'Category this week' gives the count of events in the same component category that week and its recent trend.",
    ]})
    with pd.ExcelWriter(review_path, engine="openpyxl") as writer:
        instructions.to_excel(writer, sheet_name="Instructions", index=False)
        pd.DataFrame(cases).to_excel(writer, sheet_name="Cases", index=False)
    wb = load_workbook(review_path)
    wb["Instructions"].column_dimensions["A"].width = 140
    for row in wb["Instructions"].iter_rows(min_row=2):
        row[0].alignment = Alignment(wrap_text=True, vertical="top")
    ws = wb["Cases"]
    answer_cols = ("Your action", "If negotiate: what would you ask for?", "How confident are you?",
                   "What drove your decision?", "What information was missing or misleading?")
    style(ws, {"Case": 6, "Week (Mon-Sun)": 12, "Date(s) reported": 14, "Category": 14, "Component": 18,
               "Suppliers named": 18, "What is changing": 24, "Facts reported": 48, "Summary": 48,
               "Independent sources": 26, "Category this week": 34, "Evidence (quotes)": 70, "Links": 40,
               "Your action": 22, "If negotiate: what would you ask for?": 26, "How confident are you?": 14,
               "What drove your decision?": 40, "What information was missing or misleading?": 40}, answer_cols)
    headers = [c.value for c in ws[1]]
    for name, options in (("Your action", ACTIONS), ("How confident are you?", ["High", "Medium", "Low"])):
        col = get_column_letter(headers.index(name) + 1)
        dv = DataValidation(type="list", formula1='"' + ",".join(options) + '"', allow_blank=True)
        ws.add_data_validation(dv)
        dv.add(f"{col}2:{col}{ws.max_row}")
    wb.save(review_path)

    key_path = out / "Action_Blind_Review_ANSWER_KEY_internal.xlsx"
    with pd.ExcelWriter(key_path, engine="openpyxl") as writer:
        pd.DataFrame(key).sort_values("Case").to_excel(writer, sheet_name="Answer_Key", index=False)
    wb = load_workbook(key_path)
    style(wb["Answer_Key"], {"event_id": 20, "System action": 24, "Action reason (system)": 70, "Why this case was chosen": 40})
    wb.save(key_path)
    return review_path, key_path


def compare(key_path, review_path, out_path):
    key = pd.read_excel(key_path, sheet_name="Answer_Key")
    answers = pd.read_excel(review_path, sheet_name="Cases")[["Case", "Your action", "How confident are you?",
                                                             "What drove your decision?", "What information was missing or misleading?"]]
    both = key.merge(answers, on="Case", how="left")
    both["Agree"] = both["Your action"].fillna("").str.strip() == both["System action"]
    both.to_excel(out_path, sheet_name="Comparison", index=False)
    answered = both["Your action"].notna().sum()
    print(f"{int(both.Agree.sum())} of {answered} answered cases agree with the system")
    print(pd.crosstab(both["System action"], both["Your action"].fillna("(blank)")).to_string())


if __name__ == "__main__":
    if sys.argv[1] == "--compare":
        compare(Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]))
    else:
        paths = build(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3:])
        print("saved", *paths, sep="\n  ")
