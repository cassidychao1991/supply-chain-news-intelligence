"""Test of the OneDrive copy step (pipeline/newsintel/phase2.py, built 2026-11-16; Data Contract v1.4, section 8.5).

Usage: python Spec/tests/test_onedrive_copy.py

Everything runs in a temporary folder: a copy of the newest finished week stands in for the week folder and an empty
temporary folder stands in for OneDrive. The real OneDrive folder is never read or written, no email is sent
(alerts are switched off in the temporary settings) and no LLM is called (Step 4's scripts are replaced by stand-ins).
Since 2026-11-20 a copy problem sends no email of its own: the weekly summary that Step 4 sends reports it (with
email switched off it is only recorded in alerts_sent.csv, as NOT_SENT).
Prints one row per check and exits with 1 when any check fails.
"""
import json
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT / "pipeline"))
from newsintel import phase2                                                    # noqa: E402
from newsintel.common import Config, file_hash, read_table, week_label         # noqa: E402

results = []


def check(code, what, ok, detail=""):
    results.append((code, "PASS" if ok else "FAIL", what, str(detail)))
    print(f"{code:4} {'PASS' if ok else 'FAIL'}  {what}" + (f"  [{detail}]" if detail and not ok else ""))


def newest_week():
    """The newest week folder that has a Power BI file and contract tables: (week_start, folder)."""
    for folder in sorted((PROJECT / "pipeline_data" / "weekly").glob("20??-W??"), reverse=True):
        year, number = folder.name.split("-W")
        week_start = date.fromisocalendar(int(year), int(number), 1)
        if phase2.workbook_path(type("C", (), {"data_dir": PROJECT / "pipeline_data"}), week_start).exists() \
                and (folder / "contract_tables" / "build_summary.json").exists():
            return week_start, folder
    raise SystemExit("No finished week found in pipeline_data/weekly/ to test with.")


def settings(tmp, onedrive):
    """A temporary config.toml: the project's own settings, with the test's OneDrive folder and no email."""
    text = (PROJECT / "pipeline" / "config.toml").read_text(encoding="utf-8")
    text = re.sub(r'(?m)^onedrive_dir\s*=\s*"[^"]*"', f"onedrive_dir   = '{onedrive}'" if onedrive else 'onedrive_dir   = ""', text)
    text = re.sub(r"(?m)^enabled(\s*)=(\s*)true", r"enabled\1=\2false", text)
    path = tmp / "config_test.toml"
    path.write_text(text, encoding="utf-8")
    cfg = Config(path)
    cfg.data_dir = tmp / "data"
    return cfg


def main():
    week_start, real_folder = newest_week()
    week = week_label(week_start)
    tmp = Path(tempfile.mkdtemp(prefix="newsintel_onedrive_test_"))
    try:
        folder = tmp / "data" / "weekly" / week
        folder.mkdir(parents=True)
        real_book = phase2.workbook_path(type("C", (), {"data_dir": PROJECT / "pipeline_data"}), week_start)
        book = folder / real_book.name
        shutil.copy2(real_book, book)
        fixture = tmp / "fixture_tables"
        shutil.copytree(real_folder / "contract_tables", fixture)
        drive = tmp / "fake_onedrive" / "WEB"
        log = tmp / "data" / "state" / "onedrive_copy_log.csv"
        alerts = tmp / "data" / "state" / "alerts_sent.csv"
        print(f"Week used: {week} ({book.name}); temporary folder: {tmp}\n")

        # T1 no folder set
        cfg = settings(tmp, None)
        r = phase2.copy_to_onedrive(cfg, week_start, True)
        check("T1", "onedrive_dir empty: nothing copied, nothing recorded", r["onedrive_copy"] == "NOT_CONFIGURED" and not log.exists(), r)

        # T2 folder missing
        cfg = settings(tmp, drive)
        r = phase2.copy_to_onedrive(cfg, week_start, True)
        check("T2", "folder missing: FOLDER_MISSING, recorded, no email of its own", r["onedrive_copy"] == "FOLDER_MISSING"
              and "FOLDER_MISSING" in read_table(log).status.tolist() and len(read_table(alerts)) == 0, r)

        # T3 dry run
        drive.mkdir(parents=True)
        r = phase2.copy_to_onedrive(cfg, week_start, True, dry_run=True)
        check("T3", "dry run: says WOULD_COPIED and writes nothing", r["onedrive_copy"] == "WOULD_COPIED" and not any(drive.iterdir()), r)

        # T4 copy
        r = phase2.copy_to_onedrive(cfg, week_start, True)
        target = drive / book.name
        check("T4", "copy: the file arrives and is identical", r["onedrive_copy"] == "COPIED" and target.exists()
              and file_hash(target) == file_hash(book), r)
        check("T4b", "copy: recorded in state/onedrive_copy_log.csv", "COPIED" in read_table(log).status.tolist())

        # T5 again
        before = target.stat().st_mtime_ns
        r = phase2.copy_to_onedrive(cfg, week_start, True)
        check("T5", "same file already there: left as it is, no email", r["onedrive_copy"] == "ALREADY_THERE"
              and target.stat().st_mtime_ns == before and len(read_table(alerts)) == 0, r)

        # T6 a different file of the same name
        target.write_bytes(b"another file with the same name")
        r = phase2.copy_to_onedrive(cfg, week_start, True)
        check("T6", "different file of the same name: not overwritten, no email of its own", r["onedrive_copy"] == "EXISTS_DIFFERENT"
              and target.read_bytes() == b"another file with the same name" and len(read_table(alerts)) == 0, r)
        target.unlink()

        # T7 Power BI file check failed
        r = phase2.copy_to_onedrive(cfg, week_start, False)
        check("T7", "Power BI file check failed: not copied", r["onedrive_copy"] == "SKIPPED_CHECK_FAILED" and not target.exists(), r)

        # T8 the command, as a person runs it
        run = subprocess.run([sys.executable, str(PROJECT / "pipeline" / "run.py"), "onedrive", "--config", str(cfg.file),
                              "--data-dir", str(cfg.data_dir), "--week", week_start.isoformat()],
                             capture_output=True, text=True)
        check("T8", "`run.py onedrive --week D`: checks the file and copies it", run.returncode == 0 and target.exists()
              and file_hash(target) == file_hash(book), run.stdout[-300:] + run.stderr[-300:])
        target.unlink()

        # T9-T11 Step 4 with stand-ins for its scripts (no LLM call, no API key read)
        (folder / "LLM_DONE.json").write_text("{}")
        check_code = {"value": 0}

        def stand_in(args, env=None, ok_codes=(0,)):
            name = Path(str(args[0])).name
            if name == "build_tables.py":
                shutil.copytree(fixture, args[3])
            return check_code["value"] if name == "check_powerbi_file.py" else 0

        def step4():
            for earlier in folder.glob("contract_tables_before_*"):     # set aside by the run before, named by the second
                shutil.rmtree(earlier)
            return phase2.run_step4(cfg, week_start, force=True)

        phase2._script, phase2._api_key = stand_in, lambda cfg: "not-a-key"
        summary = step4()
        check("T9", "Step 4 ends with the copy; STEP4_DONE.json records it", summary["status"] == "OK"
              and summary["onedrive_copy"] == "COPIED" and file_hash(target) == file_hash(book)
              and json.loads((folder / "STEP4_DONE.json").read_text())["onedrive_copy"] == "COPIED", summary.get("onedrive_copy"))
        emails = read_table(alerts)
        check("T9b", "Step 4 sends the weekly summary: one email, subject 'ready'", len(emails) == 1
              and emails.key.iloc[-1].startswith(f"summary:{week}:") and " ready - " in emails.subject.iloc[-1],
              emails.to_dict("records"))
        target.unlink()

        check_code["value"] = 1
        summary = step4()
        check("T10", "Step 4, Power BI file check failed: week finished, file not copied", summary["status"] == "OK"
              and summary["powerbi_file_check"] == "FAIL" and summary["onedrive_copy"] == "SKIPPED_CHECK_FAILED"
              and not target.exists(), summary.get("onedrive_copy"))
        emails = read_table(alerts)
        check("T10b", "its summary says NOT delivered", len(emails) == 2 and "NOT delivered" in emails.subject.iloc[-1],
              emails.subject.tolist())

        check_code["value"] = 0
        drive.chmod(0o555)                                   # the folder cannot be written
        try:
            summary = step4()
        finally:
            drive.chmod(0o755)
        emails = read_table(alerts)
        check("T11", "Step 4, copy fails: the week is still finished, COPY_FAILED, summary says NOT delivered",
              summary["status"] == "OK" and summary["onedrive_copy"] == "COPY_FAILED" and not target.exists()
              and len(emails) == 3 and "NOT delivered" in emails.subject.iloc[-1], summary.get("onedrive_detail"))

        check("T12", "the week's own file was never changed", file_hash(book) == file_hash(real_book))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    failed = [r for r in results if r[1] == "FAIL"]
    print(f"\n{len(results) - len(failed)} of {len(results)} checks passed.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
