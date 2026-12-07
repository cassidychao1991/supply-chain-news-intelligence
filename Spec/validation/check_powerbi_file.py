"""Level 1 (automatic): the Power BI file keeps the fixed interface of Data Contract v1.4, section 7.1.

Usage: python check_powerbi_file.py <Step4_Review_YYYY-MM-DD.xlsx> [--target-dir DIR]
  --target-dir: the folder the file is about to be copied to (OneDrive); a file of the same name there is a FAIL,
                since an existing Monday file is never overwritten.
Prints one row per check and exits with 1 when any check fails. Nothing is changed.
"""
import re
import sys
from datetime import date
from pathlib import Path

import openpyxl

# Section 7.1, copied from v7/Step4_Review_9c18b52b.xlsx. Columns may be added; none may be renamed or removed.
FIXED = {
    "Events": ["week_start", "macro_category", "rank_in_category", "is_top_event", "date_shown", "event_summary",
               "recommended_action", "action_reason", "negotiate_stance", "action_rule_id", "market_effect",
               "signal_tags", "timeframe", "magnitude_text", "product_family", "suppliers", "driver_class",
               "first_seen_utc", "source_count", "source_names", "article_count", "record_count",
               "lean_weeks_tightening_of_3", "lean_weeks_easing_of_3", "priority_score", "representative_url", "event_id"],
    "Category_Summary": ["macro_category", "week_start", "summary_text", "event_count", "source_count", "generated_at",
                         "model_name"],
    "Weekly_Signal": ["macro_category", "week_start", "tightening_events", "easing_events", "neutral_events",
                      "mixed_events", "net_signal", "lean", "streak_weeks", "is_building", "trend_read"],
}
NAME = re.compile(r"^Step4_Review_(\d{4}-\d{2}-\d{2})\.xlsx$")


def check_file(path, target_dir=None):
    path = Path(path)
    results = []
    add = lambda code, what, ok, detail="": results.append((code, "PASS" if ok else "FAIL", what, detail))

    match = NAME.match(path.name)
    monday = None
    if match:
        try:
            monday = date.fromisoformat(match.group(1))
        except ValueError:
            pass
    add("I1", "file name Step4_Review_YYYY-MM-DD.xlsx", match is not None, path.name)
    add("I2", "the date in the name is a Monday", monday is not None and monday.weekday() == 0,
        f"{monday} ({monday:%A})" if monday else "no valid date")
    if target_dir is not None:
        add("I3", "no file of this name in the target folder (never overwrite)", not (Path(target_dir) / path.name).exists(),
            str(target_dir))

    book = openpyxl.load_workbook(path, read_only=True)
    for sheet, columns in FIXED.items():
        if sheet not in book.sheetnames:
            add("I4", f"sheet {sheet} present", False, "missing")
            continue
        header = [cell.value for cell in next(book[sheet].iter_rows(max_row=1))]
        missing = [c for c in columns if c not in header]
        add("I4", f"sheet {sheet}: every fixed column present, same spelling", not missing,
            "missing: " + ", ".join(missing) if missing else f"{len(columns)} fixed + {len(header) - len(columns)} added")
        present = [c for c in header if c in columns]
        add("I5", f"sheet {sheet}: fixed columns in the 9c18b52b order", present == columns or bool(missing),
            "" if present == columns else "order differs")
    events = book["Events"] if "Events" in book.sheetnames else None
    if events is not None:
        add("I6", "Events has at least one row", events.max_row > 1, f"{max(events.max_row - 1, 0)} rows")
    return results


if __name__ == "__main__":
    args = sys.argv[1:]
    target = None
    if "--target-dir" in args:
        i = args.index("--target-dir")
        target = args[i + 1]
        args = args[:i] + args[i + 2:]
    if len(args) != 1:
        sys.exit(__doc__)
    rows = check_file(args[0], target)
    for code, result, what, detail in rows:
        print(f"{code:4s} {result:5s} {what:70s} {detail}")
    failed = sum(r[1] == "FAIL" for r in rows)
    print(f"{len(rows) - failed} PASS, {failed} FAIL")
    sys.exit(1 if failed else 0)
