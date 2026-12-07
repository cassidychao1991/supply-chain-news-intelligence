"""Review workbook / Power BI file for one Step 4 build.

Usage:
    python build_review_workbook.py <output folder of build_tables.py> <output .xlsx>
        One workbook from the cumulative tables (<folder>/cumulative/), every week built so far.
    python build_review_workbook.py <output folder of build_tables.py> <target folder> --week 2026-W43[,2026-W44|all]
        Weekly output (contract 7.1, 8.4): one Power BI file per reporting week, from <folder>/weekly/<week>/, holding
        only that week's rows. The file is named Step4_Review_<Monday of the weekly run>.xlsx, the Monday after the
        week closes (week_start + 7 days). An existing file is never overwritten. "all" builds every weekly folder.

Nothing here changes a table; the unmapped grouping is a reading aid for possible Keyword Master additions, not a mapping.
"""
import json
import sys
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

# Reading aid for the Unmapped records: first group whose pattern the entity matches.
UNMAPPED_GROUPS = [
    ("GPU product names (RTX, GB202, Radeon)", r"rtx|geforce|gb20\d|radeon"),
    ("Semiconductor equipment (Exclude rows, out of scope by design)", r"euv|duv|lithograph|equipment|implant|scanner|tool|chuck"),
    ("Passive wording the Keyword Master does not list", r"capacitor|tantalum|passive|resistor|inductor|mlcc"),
    ("Electromechanical, connectors, power supplies, thermal (no category)", r"electromechanical|connector|interconnect|power suppl|thermal|cooling|cable"),
    ("Generic words (electronic components, semiconductors, ICs)", r"electronic components|semiconductor|\bics?\b|chips?\b|components|parts|products"),
    ("Generic memory words (RAM, storage)", r"\bram\b|storage|hdd|ssd|hard drive"),
    ("Power and analog IC wording not listed", r"power management|driver ic|pmic|wide-bandgap|\bgan\b|\bsic\b"),
    ("Capacity of a named company or site", r"capacity|production"),
    ("Materials and minerals", r"material|mineral|metal|rare earth|copper|gold|silver|helium"),
]
WIDTH = {"evidence": 80, "article_title": 50, "example_entities": 90, "representative_url": 40,
         "source_url": 40, "raw_entity": 32, "event_summary": 60, "action_reason": 70, "summary_text": 90, "Item": 44, "Value": 44, "trend_read": 34, "coverage_note": 50, "source_names": 40, "signal_tags": 40,
         "lead_time_table_subcategory": 30}


def unmapped_group(entity):
    text = str(entity).lower()
    for name, pattern in UNMAPPED_GROUPS:
        if pd.Series([text]).str.contains(pattern, regex=True).iloc[0]:
            return name
    return "Other (review)"


def read_optional(path, columns=None):
    return pd.read_csv(path) if path.exists() else pd.DataFrame(columns=columns)


def build(src, out, summary, week=None):
    """Write one workbook from the tables in src. week: (label, week_start) for a weekly file, None for cumulative."""
    record = pd.read_csv(src / "record.csv")
    event = pd.read_csv(src / "event.csv")
    weekly = pd.read_csv(src / "weekly_category_signal.csv")
    event_audit = pd.read_csv(src / "event_audit.csv")
    family = read_optional(src / "product_family_summary.csv")
    coverage = read_optional(src / "weekly_coverage.csv")

    unmapped = record[record.macro_category == "Unmapped"].copy()
    unmapped["review_group"] = unmapped.raw_entity.map(unmapped_group)
    unmapped_summary = (unmapped.groupby("review_group")
                        .agg(records=("record_id", "size"),
                             example_entities=("raw_entity", lambda s: "; ".join(s.str.lower().value_counts().index[:6])))
                        .sort_values("records", ascending=False).reset_index())

    events = event.merge(event_audit[["event_id", "record_count", "source_names", "lean_weeks_tightening_of_3", "lean_weeks_easing_of_3"]],
                         on="event_id", how="left")
    events = events.sort_values(["week_start", "macro_category", "rank_in_category"])[[
        "week_start", "macro_category", "rank_in_category", "is_top_event", "date_shown", "event_summary", "recommended_action", "action_reason", "negotiate_stance", "action_rule_id",
        "market_effect", "signal_tags", "timeframe", "magnitude_text", "product_family", "suppliers", "driver_class",
        "first_seen_utc", "source_count", "source_names", "article_count", "record_count",
        "lean_weeks_tightening_of_3", "lean_weeks_easing_of_3", "priority_score", "representative_url", "event_id"]
        # Columns added after the 9c18b52b file (section 7.1: adding is allowed, the fixed columns above stay as they are):
        # signal_type, family_summary_id (2026-10-29); display_page, lead_time_table_subcategory, signal_strength (2026-11-01);
        # member_record_ids (2026-11-02: the event's records, "; "-separated, to join the Records sheet's record_id).
        + [c for c in ("signal_type", "family_summary_id", "display_page", "lead_time_table_subcategory", "signal_strength",
                       "member_record_ids")
           if c in events.columns]]

    action_by_category = pd.crosstab([event.week_start, event.macro_category], event.recommended_action, margins=True, margins_name="Total")
    rule_by_category = pd.crosstab(event.macro_category, event.action_rule_id, margins=True, margins_name="Total")
    countable = record[record.is_countable]
    records_view = record[[
        "macro_category", "subcategory", "product_family", "raw_entity", "signal_type", "raw_direction", "market_effect",
        "timeframe", "magnitude_text", "reference_period", "supplier", "driver_class", "confidence", "is_countable",
        "source_name", "pub_datetime_utc", "evidence", "article_title", "source_url", "record_id"]
        + [c for c in ("signal_role", "comparison_base", "magnitude_counted") if c in record.columns]].sort_values(
        ["is_countable", "macro_category", "product_family"], ascending=[False, True, True])

    validation = "none" if not any(summary["validation_failures"].values()) else str(summary["validation_failures"])
    if week is None:
        overview = pd.DataFrame([
            ("Run", summary["run_id"]),
            ("Publication window", " to ".join(summary["publication_window"])),
            ("Schema", summary["schema_version"]),
            ("Keyword Master", summary["keyword_master"]),
            ("Records (03B)", summary["records"]),
            ("Countable records (rule 4.7)", summary["countable"]),
            ("Not counted: Unmapped", summary["not_counted"].get("Unmapped", 0)),
            ("Not counted: quote not found", summary["not_counted"].get("Quote not found", 0)),
            ("Reporting weeks", ", ".join(summary.get("reporting_weeks", []))),
            ("Events (rule 5.1, closed per week)", summary["events"]),
            *[(f"Events: {k}", v) for k, v in summary.get("events_by_week", {}).items()],
            *[(f"Late articles: {k}", v) for k, v in summary.get("late", {}).items()],
            *[(f"Events: {k}", v) for k, v in summary["events_by_category"].items()],
            *[(f"Action: {k}", v) for k, v in summary["actions"].items()],
            ("Countable records with driver_class Unknown", int((countable.driver_class == "Unknown").sum())),
            ("Validation failures (Appendix A sketch)", validation),
        ], columns=["Item", "Value"])
    else:
        # Weekly file: the counts are this week's, read from the week's own tables; run-level items are marked so.
        label, week_start = week
        not_counted = read_optional(src / "record_audit.csv", ["not_counted_because"]).not_counted_because.value_counts()
        overview = pd.DataFrame([
            ("Run", summary["run_id"]),
            ("Reporting week", f"{label} (Monday {week_start} to Sunday {week_start + timedelta(days=6)}, Pacific time)"),
            ("Weekly run (file date)", str(week_start + timedelta(days=7))),
            *([("Collection mode", coverage.collection_mode.iloc[0])] if "collection_mode" in coverage and len(coverage) else []),
            ("Schema", summary["schema_version"]),
            ("Keyword Master", summary["keyword_master"]),
            ("Records (03B)", len(record)),
            ("Countable records (rule 4.7)", int(record.is_countable.sum())),
            *[(f"Not counted: {k}", int(v)) for k, v in not_counted.items()],
            *([("Late articles", int(record.is_late.sum()))] if "is_late" in record else []),
            ("Events (rule 5.1, closed per week)", len(event)),
            *[(f"Events: {k}", int(v)) for k, v in event.macro_category.value_counts().items()],
            *([(f"Events: {k}", int(v)) for k, v in event.display_page.value_counts().items()] if "display_page" in event else []),
            *[(f"Action: {k}", int(v)) for k, v in event.recommended_action.value_counts().items()],
            ("Countable records with driver_class Unknown", int((countable.driver_class == "Unknown").sum())),
            ("Validation failures (Appendix A sketch, whole run)", validation),
        ], columns=["Item", "Value"])

    category_summary = read_optional(src / "category_summary.csv", [
        "macro_category", "week_start", "summary_text", "event_count", "source_count", "generated_at", "model_name"])
    sheets = {
        "Overview": overview,
        "Weekly_Signal": weekly,
        **({"Weekly_Coverage": coverage} if len(coverage) else {}),
        "Category_Summary": category_summary,
        "Actions_by_Category": action_by_category.reset_index(),
        "Rules_by_Category": rule_by_category.reset_index(),
        "Events": events,
        **({"Product_Family_Summary": family.sort_values(["week_start", "macro_category", "subcategory", "product_family"])} if len(family) else {}),
        "Unmapped_Summary": unmapped_summary,
        "Unmapped_Records": unmapped[["review_group", "raw_entity", "signal_type", "raw_direction", "evidence", "source_name", "record_id"]]
        .sort_values(["review_group", "raw_entity"]),
        "Records": records_view,
    }
    with pd.ExcelWriter(out, engine="openpyxl") as writer:
        for name, frame in sheets.items():
            frame.to_excel(writer, sheet_name=name, index=False)
            ws = writer.sheets[name]
            ws.freeze_panes = "A2"
            ws.auto_filter.ref = ws.dimensions
            for idx, column in enumerate(frame.columns, 1):
                cell = ws.cell(1, idx)
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill("solid", fgColor="1F4E79")
                cell.alignment = Alignment(wrap_text=True, vertical="top")
                ws.column_dimensions[get_column_letter(idx)].width = WIDTH.get(str(column), max(10, min(24, len(str(column)) + 2)))
            for row in ws.iter_rows(min_row=2):
                for cell in row:
                    cell.alignment = Alignment(wrap_text=str(ws.cell(1, cell.column).value) in WIDTH, vertical="top")
    print("saved", out)


def week_start_of(folder):
    starts = pd.read_csv(folder / "weekly_category_signal.csv").week_start.unique()
    if len(starts) != 1:
        sys.exit(f"{folder}: expected one week_start, found {list(starts)}")
    return date.fromisoformat(starts[0])


if __name__ == "__main__":
    args = sys.argv[1:]
    weeks = None
    if "--week" in args:
        i = args.index("--week")
        weeks = args[i + 1]
        args = args[:i] + args[i + 2:]
    if len(args) != 2:
        sys.exit(__doc__)
    ROOT, OUT = Path(args[0]), Path(args[1])
    summary = json.load(open(ROOT / "build_summary.json"))
    if weeks is None:
        build(ROOT / "cumulative" if (ROOT / "cumulative").exists() else ROOT, OUT, summary)
    else:
        labels = sorted(p.name for p in (ROOT / "weekly").iterdir() if p.is_dir()) if weeks == "all" else weeks.split(",")
        OUT.mkdir(parents=True, exist_ok=True)
        for label in labels:
            folder = ROOT / "weekly" / label
            week_start = week_start_of(folder)
            target = OUT / f"Step4_Review_{week_start + timedelta(days=7)}.xlsx"
            if target.exists():  # contract 7.1: an existing file is never overwritten
                print("skipped", target, "(exists)")
                continue
            build(folder, target, summary, (label, week_start))
