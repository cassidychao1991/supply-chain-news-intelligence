"""Level 1 (automatic): checks of one run's extraction and Step 4 tables (Data Contract v1.4, section 8.6).

Usage: python check_values.py <run folder> <Step 4 output folder> [--no-regression]
  run folder:    holds 02_web_chunks.csv, 03B_web_intelligence_raw_openai.csv, 03B_openai_processing_log.csv,
                 run_manifest_discovery.json (a notebook run, a re-extraction, or a weekly package after the LLM step)
  Step 4 folder: output of Spec/step4/build_tables.py (build_summary.json, cumulative/)
Writes <Step 4 folder>/checks/auto_checks.csv, prints the same rows, and exits with 1 when any check fails.
WARN rows do not fail the run; they are listed for the weekly review (level 2). Nothing else is changed.
"""
import json
import subprocess
import sys
from pathlib import Path

import pandas as pd

MAX_CHUNKS_PER_ARTICLE = 20          # notebook Cell 10: longer articles are held, not sent
NOT_FOUND_WARN, NOT_FOUND_FAIL = 0.02, 0.05
LEAD_TIME_UNITS = {"weeks", "percent"}
VERIFY = Path(__file__).resolve().parents[1] / "tests" / "verify_2026-10-30_fixes.py"


def run_checks(run, tables, regression=True):
    run, tables = Path(run), Path(tables)
    src = tables / "cumulative"
    rows = []

    def add(code, what, ok, detail="", warn=False):
        rows.append({"check": code, "result": "PASS" if ok else ("WARN" if warn else "FAIL"), "what": what, "detail": detail})

    # A. Extraction complete
    chunks = pd.read_csv(run / "02_web_chunks.csv", usecols=["chunk_id", "article_id"])
    per_article = chunks.groupby("article_id").chunk_id.transform("size")
    sent = set(chunks[per_article <= MAX_CHUNKS_PER_ARTICLE].chunk_id)
    log = pd.read_csv(run / "03B_openai_processing_log.csv")
    ok_chunks = set(log[log.llm_status == "SUCCESS"].chunk_id)
    missing = sorted(sent - ok_chunks)
    add("A1", "every chunk sent has a SUCCESS row in the 03B log", not missing,
        f"{len(sent) - len(missing)}/{len(sent)}" + (f"; missing {', '.join(missing[:5])}" if missing else ""))
    raw = pd.read_csv(run / "03B_web_intelligence_raw_openai.csv")
    unknown = sorted(set(raw.chunk_id) - sent)
    add("A2", "every record comes from a chunk that was sent", not unknown, ", ".join(unknown[:5]))
    manifest = json.loads((run / "run_manifest_discovery.json").read_text())
    usage = manifest.get("token_usage_total") or {}
    # A weekly run also logs its one API test request (stage test_smoke); compare the batch extraction stage when the
    # manifest has stages (2026-11-03, run c3b82beb: 134 requests = 133 batches + 1 test).
    stages = {s.get("stage"): s for s in manifest.get("token_usage_by_stage") or []}
    extraction = stages.get("llm_batch_extraction", usage)
    batches = log.batch_number.nunique() if "batch_number" in log else None
    add("A3", "token totals in the manifest match the requests made",
        usage.get("total_tokens", 0) > 0 and (batches is None or extraction.get("requests") == batches),
        f"extraction requests {extraction.get('requests')} vs batches {batches}; tokens {usage.get('total_tokens')}"
        + (f" (total requests {usage.get('requests')} include the API test)" if extraction is not usage else ""))

    # B. Step 4 tables
    summary = json.loads((tables / "build_summary.json").read_text())
    failures = {k: v for k, v in summary.get("validation_failures", {}).items() if v}
    add("B1", "Step 4 validation failures (Appendix A) = 0", not failures, str(failures) if failures else "")
    record = pd.read_csv(src / "record.csv")
    audit = pd.read_csv(src / "record_audit.csv")
    event = pd.read_csv(src / "event.csv")
    link = pd.read_csv(src / "event_record.csv")
    # record_id is unique within a run only: article numbers restart at WEB001 in every run, so the cumulative tables
    # repeat ids across weeks (2026-11-03, 58 of W44's ids also in W40-W43). Unique per (reporting week, record_id);
    # making ids unique across runs is open (contract 8.2 item 19).
    # The week is the record's reporting_week, not its week_start (2026-11-14): a late article keeps the week_start
    # of its publication date but is counted in the week of the run that took it, which is its event's week_start
    # (contract 5.1, 8.4). With week_start, B3 failed on every member record of a late article.
    week_of = "reporting_week" if "reporting_week" in record else "week_start"     # tables from before 2026-10-26
    in_week = record.duplicated([week_of, "record_id"]).sum()
    across = record.record_id.duplicated().sum() - in_week
    add("B2", "record_id unique within its week", in_week == 0,
        f"{in_week} duplicated within a week" + (f"; {across} ids reused across weeks (item 19)" if across else ""))
    countable = set(zip(record[record.is_countable][week_of], record[record.is_countable].record_id))
    member_week = link.merge(event[["event_id", "week_start"]], on="event_id", how="left")
    stray = member_week[[k not in countable for k in zip(member_week.week_start, member_week.record_id)]]
    add("B3", "every event member is a countable record", stray.empty, f"{len(stray)} not countable")
    empty = set(event.event_id) - set(link.event_id)
    add("B4", "every event has at least one record", not empty, ", ".join(sorted(empty)[:5]))
    share = (audit.evidence_match_status == "NOT_FOUND").mean() if len(audit) else 0
    add("B5", f"quotes not found in the page <= {NOT_FOUND_FAIL:.0%} (warn above {NOT_FOUND_WARN:.0%})",
        share <= NOT_FOUND_WARN, f"{share:.1%} ({int((audit.evidence_match_status == 'NOT_FOUND').sum())} records)",
        warn=share <= NOT_FOUND_FAIL)

    # C. Values
    sized = record[record.magnitude_value.notna()]
    lead = sized[sized.signal_type == "Lead Time"]
    bad = lead[~lead.magnitude_unit.isin(LEAD_TIME_UNITS)]
    add("C1", "a lead-time size is in weeks (or a percent change)", bad.empty, "; ".join(bad.record_id.head(5)))
    bad = sized[sized.magnitude_unit.isna()]
    add("C2", "every size has a unit", bad.empty, "; ".join(bad.record_id.head(5)))
    low, high, value = sized.get("magnitude_low"), sized.get("magnitude_high"), sized.magnitude_value
    if low is not None and high is not None:
        bad = sized[(low.notna() & (low > value + 1e-9)) | (high.notna() & (high < value - 1e-9))
                    | (high.notna() & low.isna()) | (low.notna() & high.notna() & (low > high))]
        add("C3", "range: low <= value <= high, and no high without low", bad.empty, "; ".join(bad.record_id.head(5)))
    bad = sized[(sized.magnitude_unit == "times") & (sized.magnitude_value <= 1)]
    add("C4", "a multiple (times) is above 1", bad.empty, "; ".join(bad.record_id.head(5)))
    pct = sized[sized.magnitude_unit == "percent"]
    bad = pct[(pct.magnitude_value.abs() > 100) & (pct.raw_direction == "Decreasing")]
    add("C5", "a decrease is at most 100%", bad.empty, "; ".join(bad.record_id.head(5)))
    bad = sized[sized.magnitude_text.isna()]
    add("C6", "every size is shown (magnitude_text)", bad.empty, "; ".join(bad.record_id.head(5)))
    if "magnitude_to" in record:
        bad = record[record.magnitude_to.notna() & (record.magnitude_kind != "change")]
        add("C7", "a level reached (magnitude_to) belongs to a change", bad.empty, "; ".join(bad.record_id.head(5)))

    # D. Rule regression (offline checks of Spec/tests). It checks the code, not this run's data: the scheduled weekly
    # run passes --no-regression; run it by hand after changing a rule (2026-11-09).
    if regression and VERIFY.exists():
        out = subprocess.run([sys.executable, str(VERIFY), "offline"], capture_output=True, text=True)
        last = (out.stdout.strip().splitlines() or ["no output"])[-1]
        add("D1", "rule regression: verify offline, 0 FAIL", out.returncode == 0 and " 0 FAIL" in last, last)

    frame = pd.DataFrame(rows)
    (tables / "checks").mkdir(exist_ok=True)
    frame.to_csv(tables / "checks" / "auto_checks.csv", index=False)
    return frame


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--no-regression"]
    if len(args) != 2:
        sys.exit(__doc__)
    frame = run_checks(*args, regression="--no-regression" not in sys.argv)
    pd.set_option("display.width", 220); pd.set_option("display.max_colwidth", 90)
    print(frame.to_string(index=False))
    counts = frame.result.value_counts()
    print(f"{counts.get('PASS', 0)} PASS, {counts.get('WARN', 0)} WARN, {counts.get('FAIL', 0)} FAIL")
    sys.exit(1 if counts.get("FAIL", 0) else 0)
