"""Phase 2 of the scheduled pipeline (Data Contract v1.4, section 8.4; built 2026-11-09): after the weekly package,
the LLM extraction and Step 4 run on this computer, without Colab.

LLM extraction (`run_llm`): the package files are copied into weekly/<week>/<week>-LLM-Output/ (the layout of
2026-W44, whose Colab output folder held the package files and the 03B-03D outputs), and the notebook's own cells
run on that folder, as in Colab: Cell 2 settings, 11B (load the package), the API-key cell, 13-15 (schema, prompt,
extraction function), 16 (two-chunk API test), 17A, 17, 18, 18B, 18C and the File 3B export. The Colab-only cells
(Drive, getpass prompt, downloads) and Cell 16B (prompt test on an earlier run) are not run. The OpenAI key is read
from `api_key_file` into this process's environment only; it is never printed or written.
There is no token limit (owner's decision 2026-11-09: collect the weekly token counts first, set a limit later;
contract 8.2). Every run is recorded in state/llm_run_log.csv.

Step 4 (`run_step4`): Spec/step4/build_tables.py on the LLM output folder into weekly/<week>/contract_tables/ (the
week alone, no earlier weeks: decided 2026-11-03), write_event_text.py, the level 1 checks (check_values.py),
the review list (build_review_list.py), the Power BI file Step4_Review_<Monday>.xlsx in the week folder
(build_review_workbook.py --week; an existing file is never overwritten) and check_powerbi_file.py.

OneDrive copy (`copy_to_onedrive`, built 2026-11-16): when the Power BI file check passes, the file is copied into
`[paths] onedrive_dir`, a folder that the OneDrive app syncs and Power BI reads. A file of the same name there is
never overwritten: the same content is left as it is, a different content is left there and reported. A copy
problem never fails Step 4; it is reported in the weekly summary, and `run.py onedrive --week D` copies the file by
hand afterwards. Every attempt is recorded in state/onedrive_copy_log.csv. With `onedrive_dir` empty nothing is copied.

Email (2026-11-20, newsintel/alert.py): a failed LLM extraction or Step 4 sends one blocking alert; a finished Step 4
sends the weekly summary (newsintel/summary.py), which reports failed chunks, failed checks and OneDrive problems.

Markers in weekly/<week>/: LLM_DONE.json, STEP4_DONE.json; on failure LLM_FAILED.json or STEP4_FAILED.json, which
stop the scheduler from trying again (no repeated payment, no failure every 30 minutes) and send one email alert.
To try again: fix the cause, delete the *_FAILED.json file (the next scheduled call runs it), or run
`run.py llm --week D` / `run.py step4 --week D` by hand.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
from datetime import timedelta
from pathlib import Path

import pandas as pd

from .alert import AlertedFailure, send_alert  # noqa: F401  (AlertedFailure is imported from here by older code)
from .common import PROJECT_DIR, append_table, file_hash, now_utc, week_label
from .nbrunner import NotebookRunner

PACKAGE_FILES = ("00I_public_access_and_date_filter_log.csv", "01_web_articles_staging.csv", "02_web_chunks.csv",
                 "run_manifest_discovery.json")
STEP4 = PROJECT_DIR / "Spec" / "step4"
VALIDATION = PROJECT_DIR / "Spec" / "validation"


def llm_output_dir(cfg, week_start):
    label = week_label(week_start)
    return cfg.data_dir / "weekly" / label / f"{label}-LLM-Output"


def _api_key(cfg):
    path = Path(cfg.raw.get("phase2", {}).get("api_key_file", "~/.openai_api_key")).expanduser()
    if not path.exists():
        raise RuntimeError(f"OpenAI key file {path} not found (config.toml [phase2] api_key_file).")
    key = path.read_text(encoding="utf-8").strip()
    if not key:
        raise RuntimeError(f"OpenAI key file {path} is empty.")
    return key


def _set_aside(path):
    """Keep an earlier attempt's folder under a new name instead of deleting it."""
    if path.exists():
        target = path.with_name(f"{path.name}_before_{now_utc():%Y%m%dT%H%M%S}")
        path.rename(target)
        print(f"Earlier output kept as {target.name}")


def _error_text(exc):
    """The error as text, with anything that looks like an API key (even masked by the library) removed."""
    return re.sub(r"sk-[\w*.-]+", "sk-[removed]", f"{type(exc).__name__}: {exc}")


STAGE_WORDS = {"LLM extraction": "the LLM extraction (the paid step in which the OpenAI model reads the week's articles)",
               "Step 4": "Step 4 (the step that turns the extracted facts into events, tables and the Power BI file)"}


def _fail(cfg, week, stage, marker, summary, exc, how_to):
    summary.update({"status": "FAILED", "error": _error_text(exc), "finished_utc": now_utc().isoformat()})
    marker.write_text(json.dumps(summary, indent=2, default=str))
    what = STAGE_WORDS.get(stage, f"the {stage} step")
    send_alert(cfg, f"{stage}-failed:{week}:{summary['started_utc']}", f"{week}: {stage} failed - the week is held",
               f"What happened: {what} of {week} stopped with an error.\nError: {summary['error']}\n\n"
               "What it means: this week's Power BI file is not built, so Power BI still shows last week. The step "
               "is not tried again by itself, so nothing is paid twice.\n\n"
               f"What to do: {how_to}\nWhen the step has run again, the weekly summary email follows.\n\n"
               f"Marker file: {marker}")
    raise AlertedFailure(summary["error"]) from None


# ---------------------------------------------------------------- LLM extraction
def package_ready(cfg, week_start):
    """'ready', 'waiting' (a person must decide), 'rejected' or 'missing'."""
    folder = cfg.data_dir / "weekly" / week_label(week_start)
    done = folder / "DONE.json"
    if not done.exists():
        return "missing"
    decision = json.loads(done.read_text()).get("decision")
    if decision == "AUTO_APPROVED":
        return "ready"
    pending = folder / f"pending_{week_label(week_start)}.json"
    person = json.loads(pending.read_text()).get("checkpoint_decision") if pending.exists() else None
    return {"APPROVED": "ready", "REJECTED": "rejected"}.get(person, "waiting")


def run_llm(cfg, week_start, force=False):
    week = week_label(week_start)
    folder = cfg.data_dir / "weekly" / week
    out = llm_output_dir(cfg, week_start)
    done, failed = folder / "LLM_DONE.json", folder / "LLM_FAILED.json"
    if done.exists() and not force:
        print(f"LLM extraction {week} already done.")
        return json.loads(done.read_text())
    state = package_ready(cfg, week_start)
    if state != "ready":
        raise RuntimeError(f"Weekly package {week} is not ready for the LLM step ({state}).")
    started = now_utc()
    summary = {"reporting_week": week, "stage": "llm_extraction", "started_utc": started.isoformat(), "status": "RUNNING"}
    failed.unlink(missing_ok=True)
    try:
        _set_aside(out)
        out.mkdir(parents=True)
        for name in PACKAGE_FILES:
            shutil.copy2(folder / name, out / name)
        for check_file in folder.glob("checks_*.csv"):
            shutil.copy2(check_file, out / check_file.name)
        manifest_path = out / "run_manifest_discovery.json"
        manifest = json.loads(manifest_path.read_text())
        if manifest.get("checkpoint_decision") == "PENDING_REVIEW":     # approved by a person in pending_<week>.json
            pending = json.loads((folder / f"pending_{week}.json").read_text())
            manifest.update({"checkpoint_decision": "APPROVED", "checkpoint_reviewer": pending.get("checkpoint_reviewer")})
        manifest["pipeline_phase"] = "2 (scheduled LLM extraction on this computer)"
        manifest_path.write_text(json.dumps(manifest, indent=2, default=str))
        summary["weekly_run_id"] = manifest.get("run_id")

        os.environ["OPENAI_API_KEY"] = _api_key(cfg)        # this process only; never printed or written
        nb = NotebookRunner(cfg.notebook)
        ns = nb.run("MODEL_NAME = ", regex={
            r'^OUTPUT_DIR = Path\(.*\)$': f"OUTPUT_DIR = Path({str(out)!r})",
            r'^SOURCE_MASTER_PATH = Path\(.*$': f"SOURCE_MASTER_PATH = Path({str(cfg.source_master)!r})",
            r'^KEYWORD_MASTER_PATH = Path\(.*$': f"KEYWORD_MASTER_PATH = Path({str(cfg.keyword_master)!r})",
        })
        nb.run("CELL 11B - LOAD A WEEKLY PACKAGE", regex={r'^PACKAGE_DIR = None\b': f"PACKAGE_DIR = Path({str(out)!r})"})
        if ns.get("CHECKPOINT_DECISION") != "APPROVED":
            raise RuntimeError("Cell 11B did not find an approved Checkpoint 1 decision in the package.")
        summary["model"] = ns["MODEL_NAME"]
        # Colab order, except that the File 3B export runs right after Cell 17 and the API's usage rows are saved
        # at once (03C), so a paid result survives an error in the QA cells. Cell 18C needs names set by 18B
        # (articles_processed, chunks_processed), so 18 and 18B run before it (fixed 2026-11-09 after W45).
        for marker in ("Securely load the OpenAI API key", "class IntelligenceRecord(BaseModel)", 'SYSTEM_PROMPT = """',
                       "def build_batch_prompt", "CELL 16 - OPENAI MULTI-CHUNK TEST", "CELL 17A - PRE-RUN TOKEN ESTIMATE",
                       "CELL 17 - OPENAI BATCH INTELLIGENCE EXTRACTION",
                       'file3_path = OUTPUT_DIR / "03B_web_intelligence_raw_openai.csv"'):
            print(f"\n----- notebook: {marker}")
            nb.run(marker)
        pd.DataFrame(ns["LLM_USAGE_LOG"]).to_csv(out / "03C_token_usage_log.csv", index=False)   # rewritten by 18C
        for marker in ("CELL 18 - FILE 3B QUALITY ASSURANCE", "CELL 18B - OBSERVED LLM COST BENCHMARK",
                       "CELL 18C - TOKEN CONSUMPTION"):
            print(f"\n----- notebook: {marker}")
            nb.run(marker)

        log = pd.read_csv(out / "03B_openai_processing_log.csv")
        tokens = pd.read_csv(out / "03D_token_summary.csv").set_index("stage")
        total = tokens.loc["TOTAL"] if "TOTAL" in tokens.index else tokens.iloc[-1]
        failed_chunks = log[log.llm_status == "FAILED"]
        summary.update({
            "status": "OK", "chunks_sent": int((log.llm_status != "SKIPPED_TOO_LONG").sum()),
            "chunks_failed": int(len(failed_chunks)), "batches_failed": int(failed_chunks.batch_number.nunique()),
            "chunks_missing_from_response": int((log.llm_status == "MISSING_FROM_RESPONSE").sum()),
            "records": int(len(pd.read_csv(out / "03B_web_intelligence_raw_openai.csv"))),
            "requests": int(total["requests"]), "input_tokens": int(total["input_tokens"]),
            "cached_input_tokens": int(total["cached_input_tokens"]), "output_tokens": int(total["output_tokens"]),
            "reasoning_tokens": int(total["reasoning_tokens"]), "total_tokens": int(total["total_tokens"]),
            "token_estimate_package": manifest.get("token_estimate"),
            "minutes": round((now_utc() - started).total_seconds() / 60, 1), "finished_utc": now_utc().isoformat(),
        })
    except Exception as exc:
        traceback.print_exc()
        append_table(cfg.state_dir / "llm_run_log.csv", [{**summary, "status": "FAILED", "error": _error_text(exc)}])
        _fail(cfg, week, "LLM extraction", failed, summary, exc,
              "Read the log in pipeline_data/logs/, fix the cause, then delete LLM_FAILED.json in the week folder "
              "(the next scheduled call runs the step again; this calls the OpenAI API again) or run "
              f"`pipeline/run.py llm --week {week_start.isoformat()}`.")
    finally:
        os.environ.pop("OPENAI_API_KEY", None)
    append_table(cfg.state_dir / "llm_run_log.csv", [summary])
    done.write_text(json.dumps(summary, indent=2, default=str))
    print(json.dumps(summary, indent=2, default=str))
    # Failed or missing chunks do not stop the week; the weekly summary reports them (2026-11-20).
    return summary


# ---------------------------------------------------------------- OneDrive copy
COPY_PROBLEMS = ("FOLDER_MISSING", "EXISTS_DIFFERENT", "COPY_FAILED")


def workbook_path(cfg, week_start):
    """The week's Power BI file: named after the Monday that follows the reporting week."""
    return cfg.data_dir / "weekly" / week_label(week_start) / f"Step4_Review_{(week_start + timedelta(days=7)).isoformat()}.xlsx"


def copy_to_onedrive(cfg, week_start, check_passed, dry_run=False, started=None):
    """Copy the week's Power BI file into `onedrive_dir`. Never overwrites and never raises.

    Returns {"onedrive_copy": status, "onedrive_detail": text}. Status: NOT_CONFIGURED, SKIPPED_CHECK_FAILED, COPIED,
    ALREADY_THERE (same content), or a problem that the weekly summary reports as "NOT delivered": FOLDER_MISSING,
    EXISTS_DIFFERENT, COPY_FAILED. With dry_run the result starts with WOULD_ and nothing is written or recorded.
    """
    week = week_label(week_start)
    workbook = workbook_path(cfg, week_start)
    folder = cfg.onedrive_dir
    target = folder / workbook.name if folder else None
    try:
        if folder is None:
            status, detail = "NOT_CONFIGURED", "onedrive_dir is empty in config.toml; nothing copied"
        elif not workbook.exists():
            status, detail = "COPY_FAILED", f"{workbook} not found"
        elif not check_passed:
            status, detail = "SKIPPED_CHECK_FAILED", "the Power BI file check failed; the file was not copied"
        elif not folder.is_dir():
            status, detail = "FOLDER_MISSING", f"{folder} is not a folder on this computer (is OneDrive signed in and syncing?)"
        elif target.exists():
            same = file_hash(target) == file_hash(workbook)
            status = "ALREADY_THERE" if same else "EXISTS_DIFFERENT"
            detail = (f"{target} already holds this file" if same else
                      f"{target} exists with a different content; it was not overwritten")
        elif dry_run:
            status, detail = "COPIED", f"{workbook.name} -> {folder}"
        else:
            with open(target, "xb") as handle:          # "x": fails if the name exists, so nothing is ever overwritten
                handle.write(workbook.read_bytes())
            if file_hash(target) != file_hash(workbook):
                raise RuntimeError(f"{target} differs from the source after the copy")
            status, detail = "COPIED", f"{workbook.name} -> {folder}"
    except Exception as exc:
        status, detail = "COPY_FAILED", _error_text(exc)
    if dry_run:
        print(f"OneDrive copy {week} (dry run, nothing written): WOULD_{status} - {detail}")
        return {"onedrive_copy": f"WOULD_{status}", "onedrive_detail": detail}
    print(f"OneDrive copy {week}: {status} - {detail}")
    try:
        if status != "NOT_CONFIGURED":
            append_table(cfg.state_dir / "onedrive_copy_log.csv", [{
                "reporting_week": week, "file": workbook.name, "status": status, "detail": detail,
                "target_dir": folder, "at_utc": now_utc().isoformat()}])
    except Exception as exc:                            # the record never stops a job
        print(f"OneDrive copy {week}: could not record ({_error_text(exc)})")
    return {"onedrive_copy": status, "onedrive_detail": detail}


def run_onedrive(cfg, week_start, dry_run=False):
    """`run.py onedrive`: check the week's Power BI file again and copy it. Calls no LLM."""
    workbook = workbook_path(cfg, week_start)
    if not workbook.exists():
        raise RuntimeError(f"{workbook} not found; Step 4 of {week_label(week_start)} has not built it.")
    if cfg.onedrive_dir is None:
        raise RuntimeError("onedrive_dir is empty in config.toml ([paths]); set it to the folder that OneDrive syncs.")
    powerbi_ok = _script([VALIDATION / "check_powerbi_file.py", workbook], ok_codes=(0, 1)) == 0
    return copy_to_onedrive(cfg, week_start, powerbi_ok, dry_run=dry_run)


# ---------------------------------------------------------------- Step 4
def _script(args, env=None, ok_codes=(0,)):
    print(f"\n----- {' '.join(str(a) for a in args[1:3])} ...")
    result = subprocess.run([sys.executable, *map(str, args)], cwd=PROJECT_DIR, env=env, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    print(result.stdout[-6000:])
    if result.returncode not in ok_codes:
        raise RuntimeError(f"{Path(str(args[0])).name} exited with {result.returncode}: {result.stdout.strip()[-300:]}")
    return result.returncode


def run_step4(cfg, week_start, force=False):
    week = week_label(week_start)
    folder = cfg.data_dir / "weekly" / week
    run = llm_output_dir(cfg, week_start)
    tables = folder / "contract_tables"
    done, failed = folder / "STEP4_DONE.json", folder / "STEP4_FAILED.json"
    if done.exists() and not force:
        print(f"Step 4 {week} already done.")
        return json.loads(done.read_text())
    if not (folder / "LLM_DONE.json").exists():
        raise RuntimeError(f"LLM extraction {week} is not done; Step 4 cannot start.")
    started = now_utc()
    summary = {"reporting_week": week, "stage": "step4", "started_utc": started.isoformat(), "status": "RUNNING"}
    failed.unlink(missing_ok=True)
    workbook = workbook_path(cfg, week_start)
    try:
        _set_aside(tables)
        _script([STEP4 / "build_tables.py", PROJECT_DIR, run, tables, cfg.keyword_master.name])
        env = {**os.environ, "OPENAI_API_KEY": _api_key(cfg)}      # the child process only
        _script([STEP4 / "write_event_text.py", tables], env=env)
        del env
        # 1 = a check failed (recorded). --no-regression: the rule regression test (D1) checks the code, not the
        # week's data, and is run by hand after a rule change (decided 2026-11-09).
        _script([VALIDATION / "check_values.py", run, tables, "--no-regression"], ok_codes=(0, 1))
        checks = pd.read_csv(tables / "checks" / "auto_checks.csv")
        _script([VALIDATION / "build_review_list.py", run, tables, "--week", week_start.isoformat()])
        if workbook.exists():
            print(f"{workbook.name} already exists; it is never overwritten.")
        else:
            _script([STEP4 / "build_review_workbook.py", tables, folder, "--week", week])
        powerbi_ok = _script([VALIDATION / "check_powerbi_file.py", workbook], ok_codes=(0, 1)) == 0
        # Copied when the Power BI file check passes, whatever the level 1 checks say (decided 2026-11-16).
        copied = copy_to_onedrive(cfg, week_start, powerbi_ok, started=summary["started_utc"])

        build = json.loads((tables / "build_summary.json").read_text())
        text_log = tables / "llm_text_usage_log.csv"
        text_usage = pd.read_csv(text_log) if text_log.exists() else pd.DataFrame()
        text_checks = tables / "llm_text_checks.csv"
        flagged = pd.read_csv(text_checks) if text_checks.exists() else pd.DataFrame()
        summary.update({
            "status": "OK", "powerbi_file": workbook.name, "powerbi_file_check": "PASS" if powerbi_ok else "FAIL",
            **copied,
            "level1_fail": checks[checks.result == "FAIL"].check.tolist(),
            "level1_warn": checks[checks.result == "WARN"].check.tolist(),
            "event_text_requests": int(len(text_usage)),
            "event_text_tokens": int(text_usage.total_tokens.sum()) if len(text_usage) else 0,
            "event_texts_to_check": int((flagged.result == "CHECK").sum()) if len(flagged) else 0,
            "records": build.get("records"), "countable": build.get("countable"), "events": build.get("events"),
            "actions": build.get("actions"),
            "minutes": round((now_utc() - started).total_seconds() / 60, 1), "finished_utc": now_utc().isoformat(),
        })
    except Exception as exc:
        traceback.print_exc()
        append_table(cfg.state_dir / "step4_run_log.csv", [{**summary, "status": "FAILED", "error": _error_text(exc)}])
        _fail(cfg, week, "Step 4", failed, summary, exc,
              "Read the log in pipeline_data/logs/, fix the cause, then delete STEP4_FAILED.json in the week folder "
              f"(the next scheduled call runs Step 4 again) or run `pipeline/run.py step4 --week {week_start.isoformat()}`. "
              "The LLM extraction is not repeated.")
    append_table(cfg.state_dir / "step4_run_log.csv", [{k: json.dumps(v) if isinstance(v, (dict, list)) else v
                                                        for k, v in summary.items()}])
    done.write_text(json.dumps(summary, indent=2, default=str))
    print(json.dumps(summary, indent=2, default=str))
    # One summary email per finished week (2026-11-20): delivery, numbers, failed checks and warnings in plain words.
    try:
        from .summary import send_week_summary
        send_week_summary(cfg, week_start)
    except Exception as exc:                            # the email never stops a job
        print(f"Weekly summary {week}: not sent ({_error_text(exc)})")
    return summary
