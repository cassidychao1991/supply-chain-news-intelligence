"""Weekly summary email (Data Contract v1.4, section 8.4; built 2026-11-20).

Sent once when Step 4 of a week has finished (scheduled or by hand). It replaces the per-step emails of 2026-11-09:
the failed-chunk alert, the "checks need a person" alert and the OneDrive alert are now items of this email.
Its subject gives the status, so a reader knows from the inbox whether to act:

  ready - no action needed          the file is built and in the OneDrive folder; nothing needs a person
  ready - N item(s) to check        the file is delivered, but something may make its figures wrong or incomplete
  NOT delivered - action needed     the file is not in the OneDrive folder (Power BI keeps showing the last week)

What counts as an item to check (everything else is listed "for information"):
  - a level 1 check in SERIOUS_LEVEL1 failed (events or counts may be wrong);
  - more than SHARE_LIMIT of the chunks sent to the model were not extracted (events are missing);
  - more than SHARE_LIMIT of the week's articles were removed by the lineage check H1;
  - two or more daily collection runs of the week did not finish (articles may be missing).
Every item is written for a reader who does not know the check codes: what was found, what it means for the report
and, for items to check, what to do. The check code follows in brackets for whoever looks it up.
`run.py summary --week D --dry-run` prints the email of a finished week without sending it.
"""
import json
from datetime import datetime, timedelta

import pandas as pd

from .alert import send_alert
from .common import week_label

SERIOUS_LEVEL1 = {"A2", "B1", "B2", "B3", "B4"}     # facts not traceable, Step 4 validation, ids, event members
SHARE_LIMIT = 0.05
COPY_PROBLEMS = ("FOLDER_MISSING", "EXISTS_DIFFERENT", "COPY_FAILED", "SKIPPED_CHECK_FAILED")
ACTION_WORDS = {"PROCURE_EARLY": "Buy early", "NEGOTIATE": "Negotiate", "MONITOR": "Monitor", "NO_ACTION": "No action"}

# Level 1 checks of Step 4 (Spec/validation/check_values.py), in plain words. {detail} is the check's own detail.
LEVEL1_WORDS = {
    "A2": "Some extracted facts cannot be traced back to an article part that was sent to the model ({detail}).",
    "A3": "The token totals in the run file do not match the requests made ({detail}). Only the usage record is "
          "affected, not the report.",
    "B1": "Step 4's own validation found problem rows ({detail}).",
    "B2": "Some fact ids repeat within the week ({detail}), so a fact may be counted twice.",
    "B3": "Some events include facts that should not be counted ({detail}).",
    "B4": "Some events have no facts behind them ({detail}).",
    "B5": "For some facts the quoted sentence was not found word for word in the article page ({detail}). The facts "
          "stay in the report; the review list shows them.",
}
SIZE_WORDS = ("A size of change is written in an unusual form (rule: {what}; {detail}). Only the size text shown for "
              "those facts is affected, not the counts or the actions.")
TEXT_PROBLEMS = {"numbers not in the input": "a number that is not in the facts given to the model"}


def _json(path):
    return json.loads(path.read_text()) if path.exists() else {}


def _csv(path):
    return pd.read_csv(path, dtype=str, keep_default_na=False) if path.exists() else pd.DataFrame()


def _int(value, default=0):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _package_item(row):
    """(text, is_item_to_check) for a WARN row of the weekly package checks, or None when it is not reported."""
    code, value, detail = row.check.split()[0], str(row.value), str(row.detail).strip()
    if code == "H1":
        return None                                   # reported from the package summary (lineage_removed)
    if code == "W5":
        days = [d for d in detail.split("; ") if d]
        if len(days) >= 2:
            return (f"The daily collection did not finish on {', '.join(days)}. Articles of those days may be "
                    "missing from this week's report. [W5]", True)
        return (f"The daily collection did not finish on {', '.join(days)}. The next day's run usually picks up "
                "that day's articles. [W5]", False)
    texts = {
        "H2": f"A new edition of the Source Master or Keyword Master was used for the first time ({detail}). This is "
              "expected after an approved update.",
        "C2": f"{value} article(s) longer than 20 parts were not sent to the model, to keep the cost down "
              f"({detail}). Their content is not in this week's report.",
        "C1": f"The token estimate before the run ({_int(value):,}) is above the planning figure in config.toml "
              f"({_int(row.threshold):,}). A record only; nothing was stopped.",
        "V1": f"This week had {value} articles, outside the usual range of {row.threshold}. A large change can mean a "
              "news spike or a collection problem.",
        "S1": f"These sources usually have articles but had none this week: {detail}. Often a quiet week; if it "
              "repeats, the site may have changed.",
        "W1": f"One source gave more than half of this week's articles ({detail}), so the week leans on one publisher.",
        "W2": f"These sources gave more than 3 times their usual number of articles: {detail}.",
        "W3": f"Most pages of these sources could not be opened (blocked or behind a paywall): {detail}. Their news "
              "is missing this week.",
        "W4": f"{float(value or 0):.0%} of the pages checked had no publication date (usual limit 10%); such pages "
              "are left out.",
    }
    return (texts.get(code, f"{row.check}: {value} {detail}".strip()) + f" [{code}]", False)


def build_week_summary(cfg, week_start):
    """(subject, body, status) of the summary email of a finished week."""
    label = week_label(week_start)
    folder = cfg.data_dir / "weekly" / label
    prior = cfg.data_dir / "weekly" / week_label(week_start - timedelta(days=7))
    package, llm, step4 = _json(folder / "DONE.json"), _json(folder / "LLM_DONE.json"), _json(folder / "STEP4_DONE.json")
    if not step4:
        raise RuntimeError(f"Step 4 of {label} has not finished; there is no summary to send.")
    package_prior, step4_prior = _json(prior / "DONE.json"), _json(prior / "STEP4_DONE.json")

    def when(iso, day=True):
        if not iso:
            return "-"
        stamp = datetime.fromisoformat(str(iso)).astimezone(cfg.tz)
        return f"{stamp:%a %b %d %H:%M %Z}" if day else f"{stamp:%H:%M}"

    def number(value):
        return f"{_int(value):,}" if _int(value, None) is not None else "-"

    action, check, info = [], [], []
    rerun = f"`python pipeline/run.py onedrive --week {week_start.isoformat()}`"

    # ---- delivery
    copy_status, copy_detail = step4.get("onedrive_copy", ""), step4.get("onedrive_detail", "")
    workbook = step4.get("powerbi_file", "")
    copied_at = ""
    copies = _csv(cfg.state_dir / "onedrive_copy_log.csv")
    if len(copies):
        rows = copies[(copies.reporting_week == label) & copies.status.isin(["COPIED", "ALREADY_THERE"])]
        copied_at = rows.at_utc.iloc[-1] if len(rows) else ""
    if step4.get("powerbi_file_check") == "FAIL":
        action.append("The Power BI file failed its format check (sheets and columns that the report reads), so it "
                      "was not copied to the OneDrive folder and Power BI still shows last week. Read the output of "
                      "check_powerbi_file.py in the newest step4 log in pipeline_data/logs/, fix the cause, then run "
                      f"{rerun}.")
    elif copy_status == "FOLDER_MISSING":
        action.append("The OneDrive folder was not found on the pipeline computer (OneDrive signed out, or the folder "
                      f"renamed or no longer synced), so Power BI still shows last week. Restore it, then run {rerun}.")
    elif copy_status == "EXISTS_DIFFERENT":
        action.append("A different file with the same name is already in the OneDrive folder, and the pipeline never "
                      "overwrites a file, so Power BI still shows that file. Move or rename the file in OneDrive, then "
                      f"run {rerun}.")
    elif copy_status in COPY_PROBLEMS:
        action.append(f"Writing the file into the OneDrive folder failed ({copy_detail}), so Power BI still shows last "
                      f"week. Fix the cause (for example the permission for Python to write there), then run {rerun}.")
    elif copy_status in ("", "NOT_CONFIGURED"):
        info.append("No OneDrive folder is set in config.toml ([paths] onedrive_dir), so the file was not copied "
                    "anywhere; it is only in the week folder.")
    delivered = copy_status in ("COPIED", "ALREADY_THERE") and step4.get("powerbi_file_check") != "FAIL"

    # ---- extraction completeness (A1 of the level 1 checks, counted from the 03B log)
    log = _csv(folder / f"{label}-LLM-Output" / "03B_openai_processing_log.csv")
    if len(log):
        sent = int((log.llm_status != "SKIPPED_TOO_LONG").sum())
        lost = int(log.llm_status.isin(["FAILED", "MISSING_FROM_RESPONSE"]).sum())
    else:
        sent, lost = _int(llm.get("chunks_sent")), _int(llm.get("chunks_failed"))
    if lost:
        share = lost / sent if sent else 1
        text = (f"{lost} of the {sent} article parts sent to the model ({share:.1%}) came back without a result: the "
                "request failed, or the model left the part out of its answer. Any facts in those parts are missing "
                "from this week's report.")
        if share > SHARE_LIMIT:
            check.append(text + " To fill the gap, the week can be run again by hand (pipeline/README.md, 'When a "
                                "step fails'); this is paid again. [A1]")
        else:
            info.append(text + " [A1]")

    # ---- level 1 checks of Step 4 (A1 is reported above)
    level1 = _csv(folder / "contract_tables" / "checks" / "auto_checks.csv")
    for row in level1[level1.result.isin(["FAIL", "WARN"])].itertuples() if len(level1) else []:
        if row.check == "A1":
            continue
        detail = row.detail[:160] or "no detail"
        template = LEVEL1_WORDS.get(row.check) or (SIZE_WORDS if row.check.startswith("C") else "{what} ({detail}).")
        words = template.format(detail=detail, what=row.what)
        if row.result == "FAIL" and row.check in SERIOUS_LEVEL1:
            check.append(words + " Events or counts in this file may be wrong: look at "
                                 f"contract_tables/checks/auto_checks.csv before the report is used. [{row.check}]")
        else:
            info.append(f"{words} [{row.check}]")

    # ---- weekly package: lineage (H1) and the other recorded warnings
    removed = _int(package.get("lineage_removed"))
    if removed:
        kept = _int(package.get("articles"))
        text = (f"{removed} article(s) were left out before extraction because their record was broken (no "
                "publisher, no saved text, or a repeat of another article); they are listed in lineage_removed.csv "
                "in the week folder.")
        if removed / max(kept + removed, 1) > SHARE_LIMIT:
            check.append(text + " That is more than 5% of the week, so the counts are lower than they should be; "
                                "look at the list and the weekly log. [H1]")
        else:
            info.append(text + " [H1]")
    package_checks = _csv(folder / f"checks_{package.get('weekly_run_id', '')}.csv")
    for row in package_checks.itertuples() if len(package_checks) else []:
        if row.result == "PASS":
            continue
        item = _package_item(row)
        if item:
            (check if item[1] else info).append(item[0])

    texts = _csv(folder / "contract_tables" / "llm_text_checks.csv")
    flagged = texts[texts.result == "CHECK"] if len(texts) else texts
    if len(flagged):
        kinds = flagged.problems.str.split(":").str[0].str.strip().map(
            lambda k: TEXT_PROBLEMS.get(k, f"more than {k[5:]}" if k.startswith("over ") else k))
        what = "; ".join(f"{n} with {k}" for k, n in kinds.value_counts().items())
        info.append(f"{len(flagged)} texts that the model wrote for events and category summaries were flagged by "
                    f"the automatic text check ({what}). They are shown as written; contract_tables/"
                    "llm_text_checks.csv lists them.")

    # ---- status and subject
    if action:
        status, headline = "NOT delivered - action needed", "The Power BI file is built but is NOT in the OneDrive folder."
    elif check:
        status = f"ready - {len(check)} item{'s' if len(check) > 1 else ''} to check"
        headline = "The Power BI file is delivered, but some items need a look before the report is used."
    else:
        status, headline = "ready - no action needed", "The Power BI file is delivered. No action needed."
    week_end = week_start + timedelta(days=6)
    lines = [f"{label} (news of {week_start:%a %b %d} to {week_end:%a %b %d, %Y}): {headline}", ""]
    if action or check:
        lines += ["WHAT TO DO"] + [f"{i}. {item}" for i, item in enumerate(action + check, 1)] + [""]

    lines.append("DELIVERY")
    lines.append(f"File: {workbook or '-'}")
    if delivered:
        lines.append(f"Copied to the OneDrive folder at {when(copied_at or step4.get('finished_utc'))}:")
        lines.append(f"  {cfg.onedrive_dir or '(no folder is set in config.toml on this computer)'}")
        note = cfg.raw.get("alerts", {}).get("powerbi_refresh_note", "").strip()
        lines.append(note or "Power BI shows it after its next scheduled refresh.")
    else:
        lines.append(f"Not in the OneDrive folder ({copy_status or 'not set up'}). Power BI still shows last week.")
    lines.append("")

    # ---- the week in numbers
    articles = _csv(folder / "01_web_articles_staging.csv")
    events = _csv(folder / "contract_tables" / "cumulative" / "event.csv")
    signal = _csv(folder / "contract_tables" / "cumulative" / "weekly_category_signal.csv")
    lines.append("THIS WEEK")
    sources = articles.source_name.nunique() if len(articles) else 0
    last = f" (last week {number(package_prior.get('current'))})" if package_prior else ""
    lines.append(f"Articles: {number(package.get('current'))} published in the week + {number(package.get('late'))} "
                 f"late, from {sources} sources{last}")
    lines.append(f"Article parts (chunks): {number(package.get('chunks'))}; sent to the model {sent:,}; "
                 f"without a result {lost}")
    lines.append(f"Facts extracted: {number(step4.get('records'))} ({number(step4.get('countable'))} counted in events)")
    tops = int((events.is_top_event == "True").sum()) if len(events) else 0
    last = f" (last week {number(step4_prior.get('events'))})" if step4_prior else ""
    lines.append(f"Events: {number(step4.get('events'))}{last}; top events: {tops}")
    actions = step4.get("actions") or {}
    if isinstance(actions, str):
        actions = json.loads(actions)
    order = [a for a in ACTION_WORDS if a in actions] + [a for a in actions if a not in ACTION_WORDS]
    lines.append("Actions: " + "; ".join(f"{ACTION_WORDS.get(a, a)} {actions[a]}" for a in order))
    if len(signal):
        per_category = events.macro_category.value_counts() if len(events) else pd.Series(dtype=int)
        for row in signal.itertuples():
            lines.append(f"  {row.macro_category}: {per_category.get(row.macro_category, 0)} events, lean {row.lean} "
                         f"(net {_int(row.net_signal):+d}, {row.streak_weeks} week(s) in a row)")
    lines.append("")

    # ---- how the run went
    lines.append("RUN")
    lines.append(f"Weekly package: {when(package.get('started_utc'))}")
    if llm:
        lines.append(f"LLM extraction: {when(llm.get('started_utc'))} to {when(llm.get('finished_utc'), day=False)} "
                     f"({llm.get('minutes', '-')} min), {number(llm.get('total_tokens'))} tokens")
    lines.append(f"Step 4: {when(step4.get('started_utc'))} to {when(step4.get('finished_utc'), day=False)} "
                 f"({step4.get('minutes', '-')} min), {number(step4.get('event_text_tokens'))} tokens for the event texts")
    total = _int(llm.get("total_tokens")) + _int(step4.get("event_text_tokens"))
    price = float(cfg.raw.get("phase2", {}).get("usd_per_million_tokens", 0) or 0)
    cost = f", about {total / 1e6 * price:.2f} US dollars" if price > 0 else ""
    lines.append(f"Total tokens: {total:,}{cost}")
    lines.append("")

    # ---- collection and other notes
    days = [week_start + timedelta(days=i) for i in range(1, 8)]
    finished = sum((cfg.data_dir / "daily" / d.isoformat() / "DONE.json").exists() for d in days)
    lines.append(f"COLLECTION (daily runs {days[0]:%a %b %d} to {days[-1]:%a %b %d})")
    lines.append(f"Daily runs finished: {finished} of {len(days)}")
    lines.append("")
    if info:
        lines += ["FOR INFORMATION (no action needed)"] + [f"- {item}" for item in info] + [""]

    hour, minute = cfg.weekly_time
    lines.append(f"This summary is sent every week once the Power BI file is built. If neither it nor an alert has "
                 f"arrived by {(hour + 3) % 24:02d}:{minute:02d} ({cfg.tz}) on the weekly run day, check that the "
                 "pipeline computer is on and online. Codes in brackets name the check, for whoever looks it up "
                 "(Data Contract v1.4, sections 2.6 and 8.6).")
    return f"{label} {status}", "\n".join(lines), status


def send_week_summary(cfg, week_start, dry_run=False):
    """Build and send (or, with dry_run, print) the summary email of a finished week. Sent once per Step 4 run."""
    subject, body, _ = build_week_summary(cfg, week_start)
    step4 = _json(cfg.data_dir / "weekly" / week_label(week_start) / "STEP4_DONE.json")
    return send_alert(cfg, f"summary:{week_label(week_start)}:{step4.get('started_utc')}", subject, body, dry_run=dry_run)
