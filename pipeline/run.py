"""Entry point of the scheduled web pipeline.

  python pipeline/run.py due                 run whatever is due now (the scheduler calls this every 30 minutes)
  python pipeline/run.py daily [--date D]    daily discovery for a day (default: today, reporting timezone)
  python pipeline/run.py weekly [--week D]   weekly package for the reporting week starting Monday D
                                             (default: the week before the current one)
  python pipeline/run.py llm [--week D]      phase 2: LLM extraction of that week's package (OpenAI API, paid)
  python pipeline/run.py step4 [--week D]    phase 2: Step 4 tables, event texts, checks and the Power BI file
  python pipeline/run.py onedrive [--week D] copy that week's Power BI file to the OneDrive folder (no LLM);
                                             --dry-run says what would happen and writes nothing
  python pipeline/run.py summary [--week D]  send the weekly summary email of a finished week again;
                                             --dry-run prints it and sends nothing
Options: --config FILE, --data-dir DIR (testing), --force (redo a day or week already done),
         --sources "Name" ... and --max-checks N (testing a subset of sources).

`due` makes the schedule independent of the computer's timezone and of sleep: it runs the daily job once
the reporting-timezone clock has passed the daily time and today's run is not done, and the weekly job
once Monday's weekly time has passed and that Monday's daily run is done. Missed runs are caught up.
Phase 1 (2026-10-28): the weekly job prepares the package for LLM extraction; it calls no LLM.
Phase 2 (2026-11-09): after the package, `due` runs the LLM extraction and Step 4 of the same week on this computer
(newsintel/phase2.py), when [phase2] enabled = true.
2026-11-16: Step 4 ends by copying the Power BI file into [paths] onedrive_dir, when that setting is filled in.
Email (redesigned 2026-11-20, newsintel/alert.py and newsintel/summary.py): one summary email per finished week, and a blocking
alert only when the week cannot be built without a person: the weekly package is not built by the weekly alert
time ([schedule] weekly_alert_time, 14:00 on the weekly day; once per week), the LLM extraction or Step 4 fails, or no
daily run has finished for two days (once per outage). Before that time a failed package is tried again every 30
minutes without email. A failed daily run is
otherwise tried again every 30 minutes without email and reported in the summary. A job run by hand sends no alert
of its own (the person sees the error), except the phase 2 failure alerts and the summary.
"""
import argparse
import os
import shutil
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from newsintel.common import AlreadyRunning, Config, at_local, local_now, log_to, monday, single_run  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("job", choices=["due", "daily", "weekly", "llm", "step4", "onedrive", "summary"])
    parser.add_argument("--config")
    parser.add_argument("--data-dir")
    parser.add_argument("--date")
    parser.add_argument("--week")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--sources", nargs="*")
    parser.add_argument("--max-checks", type=int)
    args = parser.parse_args()
    cfg = Config(args.config)
    if args.data_dir:
        cfg.data_dir = Path(args.data_dir).expanduser().resolve()

    now = local_now(cfg)
    if shutil.which("caffeinate"):       # macOS: no idle sleep while this job runs (ends with the process)
        subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    log_file = cfg.logs_dir / f"{args.job}_{now:%Y-%m-%d}.log"
    with log_to(log_file):
        try:
            with single_run(cfg, args.job):
                if args.job == "daily":
                    from newsintel.daily import run_daily
                    run_daily(cfg, day=date.fromisoformat(args.date) if args.date else None, sources=args.sources,
                              max_checks=args.max_checks, force=args.force)
                elif args.job == "weekly":
                    from newsintel.weekly import run_weekly
                    run_weekly(cfg, week_start=date.fromisoformat(args.week) if args.week else None, force=args.force)
                elif args.job in ("llm", "step4"):
                    from newsintel.phase2 import run_llm, run_step4
                    week = date.fromisoformat(args.week) if args.week else monday(now.date()) - timedelta(days=7)
                    (run_llm if args.job == "llm" else run_step4)(cfg, week_start=monday(week), force=args.force)
                elif args.job == "onedrive":
                    from newsintel.phase2 import run_onedrive
                    week = date.fromisoformat(args.week) if args.week else monday(now.date()) - timedelta(days=7)
                    run_onedrive(cfg, week_start=monday(week), dry_run=args.dry_run)
                elif args.job == "summary":
                    from newsintel.summary import send_week_summary
                    week = date.fromisoformat(args.week) if args.week else monday(now.date()) - timedelta(days=7)
                    send_week_summary(cfg, week_start=monday(week), dry_run=args.dry_run)
                else:
                    run_due(cfg, now)
        except AlreadyRunning as exc:
            print(f"SKIPPED: {exc}")        # the next call (30 minutes later) tries again
            return 0
        except Exception as exc:
            print(f"FAILED: {type(exc).__name__}: {exc}")
            from newsintel.alert import AlertedFailure, send_alert
            # The daily, weekly and phase 2 failures of `due` have their own rules (run_due). Anything else that
            # stops a scheduled call (for example a broken setting) sends one alert a day. A job run by hand does not.
            if args.job == "due" and not isinstance(exc, AlertedFailure):
                send_alert(cfg, f"failed:due:{now.date()}:{type(exc).__name__}",
                           f"scheduled pipeline call failed ({now:%Y-%m-%d})",
                           f"What happened: the scheduled check `run.py due`, which starts every job, failed on "
                           f"{now:%Y-%m-%d %H:%M} ({cfg.tz}) before any job could finish.\nError: "
                           f"{type(exc).__name__}: {exc}\n\nWhat it means: until this is fixed, no daily collection "
                           "or weekly report runs. The scheduler tries again every 30 minutes.\n\nWhat to do: read "
                           "the newest log in pipeline_data/logs/ (due_*); a common cause is a broken setting in "
                           "pipeline/config.toml. This alert is sent once a day.")
            return 1
    return 0


def run_due(cfg, now):
    from newsintel.alert import AlertedFailure, send_alert
    from newsintel.common import week_label
    from newsintel.daily import run_daily
    from newsintel.weekly import run_weekly
    today = now.date()
    done = lambda folder, name: (cfg.data_dir / folder / name / "DONE.json").exists()   # no folder created
    daily_error = None
    if now >= at_local(cfg, today, cfg.daily_time) and not done("daily", today.isoformat()):
        try:
            run_daily(cfg, day=today)
        except Exception as exc:          # tried again at the next call; no email unless two days go by
            daily_error = exc
            print(f"Daily run {today} failed ({type(exc).__name__}: {exc}); tried again in 30 minutes.")
    check_collection(cfg, now, daily_error)
    this_monday = monday(today)
    weekly_due = at_local(cfg, this_monday, cfg.weekly_time) + timedelta(days=cfg.weekly_weekday)
    last_week = this_monday - timedelta(days=7)
    label = week_label(last_week)
    weekly_error = None
    if now >= weekly_due and not done("weekly", label) and done("daily", this_monday.isoformat()):
        try:
            run_weekly(cfg, week_start=last_week)
        except Exception as exc:          # tried again every 30 minutes; email only after the weekly alert time
            weekly_error = exc
            print(f"Weekly package {label} failed ({type(exc).__name__}: {exc}); tried again in 30 minutes.")
    if now >= weekly_due:
        check_weekly_deadline(cfg, now, last_week, weekly_error)
    if weekly_error is not None:
        raise AlertedFailure(f"weekly package {label}: {weekly_error}")
    # Phase 2: the LLM extraction, then Step 4, of the same week. A *_FAILED.json marker stops further attempts
    # until a person deletes it (no repeated payment, no failure every 30 minutes).
    if cfg.raw.get("phase2", {}).get("enabled", False) and done("weekly", week_label(last_week)):
        from newsintel.phase2 import package_ready, run_llm, run_step4
        folder = cfg.data_dir / "weekly" / week_label(last_week)
        has = lambda name: (folder / name).exists()
        if not has("LLM_DONE.json") and not has("LLM_FAILED.json") and package_ready(cfg, last_week) == "ready":
            run_llm(cfg, week_start=last_week)
        if has("LLM_DONE.json") and not has("STEP4_DONE.json") and not has("STEP4_FAILED.json"):
            run_step4(cfg, week_start=last_week)
    if daily_error is not None:
        raise AlertedFailure(f"daily run {today}: {daily_error}")
    print(f"due check at {now.isoformat()}: nothing else to run")


def check_weekly_deadline(cfg, now, week_start, error=None):
    """One alert when the week's package is not built by the weekly alert time (2026-11-20; default 14:00 on the
    weekly day). Before then a failed package is tried again every 30 minutes without email."""
    from newsintel.alert import send_alert
    from newsintel.common import week_label
    label = week_label(week_start)
    if (cfg.data_dir / "weekly" / label / "DONE.json").exists():
        return
    run_day = week_start + timedelta(days=7 + cfg.weekly_weekday)
    hm = cfg.raw.get("schedule", {}).get("weekly_alert_time", "14:00")
    deadline = at_local(cfg, run_day, tuple(int(x) for x in hm.split(":")))
    if now < deadline:
        return
    monday_run = week_start + timedelta(days=7)
    if error is not None:
        cause = f"The last attempt stopped with an error: {type(error).__name__}: {error}"
    elif not (cfg.data_dir / "daily" / monday_run.isoformat() / "DONE.json").exists():
        cause = (f"The package waits for the daily collection of {monday_run:%a %b %d}, which has not finished "
                 "(see the daily alert, if any, and the log).")
    else:
        cause = "No attempt has finished yet; the computer may have been off, asleep or offline."
    week_end = week_start + timedelta(days=6)
    send_alert(cfg, f"weekly-late:{label}", f"{label}: weekly package not built by {hm} - the week is held",
               f"What happened: the weekly package of {label} (the news of {week_start:%a %b %d} to {week_end:%a %b %d}) "
               f"was not built by {run_day:%a %b %d} {hm} ({cfg.tz}). The package gathers the week's articles for "
               f"the model; the steps after it wait for it.\n{cause}\n\n"
               "What it means: this week's Power BI file is not built yet, so Power BI still shows last week. The "
               "pipeline keeps trying every 30 minutes; once the package is built, the extraction and Step 4 follow "
               "and the weekly summary email arrives.\n\n"
               "What to do: check that the pipeline computer is on and online, read the newest log in "
               f"pipeline_data/logs/ (weekly_* or due_*), fix the cause, or run `run.py weekly --week "
               f"{week_start.isoformat()}` by hand. This alert is sent once for the week.")


def check_collection(cfg, now, error=None):
    """One alert when no daily run has finished for two days (once per outage, 2026-11-20).

    A day missed is caught by the next day's run, which reads the same listing pages; after two days articles may
    drop off those pages and be lost for good, so a person should look at the computer.
    """
    from newsintel.alert import send_alert
    root = cfg.data_dir / "daily"
    finished = []
    for folder in root.iterdir() if root.exists() else []:
        try:
            if (folder / "DONE.json").exists():
                finished.append(date.fromisoformat(folder.name))
        except ValueError:
            continue
    if not finished:
        return
    last = max(finished)
    if last >= now.date() or now < at_local(cfg, last + timedelta(days=2), cfg.daily_time):
        return
    reason = f"\nThe last attempt stopped with an error: {type(error).__name__}: {error}" if error else ""
    send_alert(cfg, f"collection-stopped:{last}", f"daily collection has not finished since {last:%a %b %d}",
               f"What happened: no daily collection run has finished since {last:%a %b %d} (checked "
               f"{now:%a %b %d %H:%M}, {cfg.tz}). The daily run visits the news sites and saves the new articles."
               f"{reason}\n\n"
               "What it means: a single missed day is usually caught up by the next day's run, which sees the same "
               "listing pages. After two days, articles may have dropped off those pages and are then lost for good, "
               "so the coming weekly report may miss news.\n\n"
               "What to do: check that the pipeline computer is on, awake and online, then read the newest log in "
               "pipeline_data/logs/ (daily_* or due_*). This alert is sent once until a daily run finishes again.")


if __name__ == "__main__":
    sys.exit(main())
