# Web pipeline - scheduled runs

Phase 1 (2026-10-28): daily discovery and the weekly package run on a schedule. Phase 2 (2026-11-09): the
week's LLM extraction and Step 4 follow the package on the same computer. OneDrive copy (2026-11-16): Step 4 ends
by copying the Power BI file into the folder that OneDrive syncs. Email (2026-11-20): one summary per finished
week, and an alert only when the week cannot be built without a person (see "Email"). Rules: Data Contract v1.4,
sections 2.6 (automated Checkpoint 1) and 8.4 (operating decisions).

## What runs when

| Job | When (America/Los_Angeles) | What it does | LLM |
| --- | --- | --- | --- |
| `daily` | every day after 06:00 | Notebook Cells 2, 2A-2B, 2H-1 to 2H-4 and 3 to 8: finds new articles, screens them, saves their cleaned text. Only pages not seen by an earlier run are checked; publication window = the run date and the day before it. A page that got no answer is checked again on the next days with the window of the day it failed (retry list, 2026-11-28) | no |
| `weekly` | Monday after 07:00, once that Monday's daily run is done | Takes the articles saved by the daily runs up to and including that Monday, for the reporting week (Mon-Sun): week's articles plus late ones (up to `late_max_days` = 7 days earlier); chunks them (notebook Cells 9-10); runs the automated Checkpoint 1 checks; writes the package | no |
| `llm` (phase 2) | Right after the package, when it is `AUTO_APPROVED` (or approved by a person) | Copies the package into `weekly/<week>/<week>-LLM-Output/` and runs the notebook's Cells 2, 11B, the key cell, 13-15, 16 (two-chunk API test), 17A, 17, the File 3B export (with the API usage rows saved at once as 03C), 18, 18B, 18C there; writes `LLM_DONE.json` and a row of `state/llm_run_log.csv` (tokens) | yes, OpenAI (paid, no limit yet) |
| `step4` (phase 2) | Right after `llm` | `Spec/step4/build_tables.py` into `weekly/<week>/contract_tables/` (the week alone), `write_event_text.py`, `check_values.py --no-regression`, `build_review_list.py`, `build_review_workbook.py --week` (`weekly/<week>/Step4_Review_<Monday>.xlsx`, never overwritten), `check_powerbi_file.py`; writes `STEP4_DONE.json` and a row of `state/step4_run_log.csv` | yes, event texts (small) |

The scheduler calls `run.py due` every 30 minutes. `due` decides from the reporting-timezone clock and the
`DONE.json` markers, so it does not depend on the computer's own timezone, and a run missed while the
computer slept is caught up at the next call.

The code is the notebook's own: `newsintel/nbrunner.py` executes the notebook cells by marker and replaces only
settings (paths, publication window, output folder). A change to the notebook's rules therefore reaches the
scheduled runs; a renamed setting makes the run fail with a clear message instead of being ignored.

## Files the jobs read and write (2026-11-09)

Everything a job needs; moving the pipeline to another computer means bringing all of these (the home-folder items are made again there).

| Kind | File | Where | Used by |
| --- | --- | --- | --- |
| Settings | `config.toml` | `pipeline/` | every job |
| Scheduler code | `run.py`; `newsintel/common.py`, `nbrunner.py`, `daily.py`, `weekly.py`, `phase2.py`, `alert.py`, `summary.py` | `pipeline/` | every job |
| Rules of collection and extraction | `Web_Extraction_OpenAI_Luna_Batched_Complete_with_Crawling_v1_Website_Discovery.ipynb` (its cells are executed) | project folder | `daily`, `weekly`, `llm` |
| Masters | `Source_Master_sample.xlsx`, `Keyword_Master_sample.xlsx` (names set in `config.toml`; Step 4 looks for the Keyword Master in this folder) | `Key Master/` | `daily`, `weekly`, `llm`, `step4` |
| Step 4 | `build_tables.py`, `write_event_text.py`, `build_review_workbook.py`, and the modules they import: `taxonomy.py`, `contract_rules.py` | `Spec/step4/` | `step4` |
| Checks | `check_values.py`, `build_review_list.py`, `check_powerbi_file.py` | `Spec/validation/` | `step4` |
| Rule regression test | `verify_2026-10-30_fixes.py offline`: its cases are written in the file; it reads no earlier run (since 2026-11-09) | `Spec/tests/` | run by hand after a rule change; not by the weekly run |
| OpenAI key | `~/.openai_api_key` (`phase2.api_key_file`) | home folder, outside the project | `llm`, `step4` |
| Gmail app password | `~/.newsintel_smtp_password` (`alerts.password_file`) | home folder, outside the project | alerts |
| Python environment | `~/.newsintel_venv` | home folder | every job |
| Scheduler entry | `~/Library/LaunchAgents/com.newsintel.pipeline.plist` (from `pipeline/schedule/macos/install.sh`) | home folder | calls `run.py due` every 30 minutes |
| Data, state, logs | `daily/`, `weekly/`, `state/` (registries, run logs, `llm_run_log.csv`, `step4_run_log.csv`, `alerts_sent.csv`, `pipeline.lock`), `logs/` | `pipeline_data/` | every job |

## Install (macOS)

1. Python environment (once). The project path contains ":", which `venv` refuses, so it lives in the home folder:

       /opt/anaconda3/bin/python3 -m venv ~/.newsintel_venv
       ~/.newsintel_venv/bin/python -m pip install -r pipeline/requirements-lock.txt   # exact versions we ran

2. Schedule: `zsh pipeline/schedule/macos/install.sh` (remove with `uninstall.sh`).
3. Keep the computer on and plugged in, logged in, and set to not sleep while on power.

Windows (no script supplied, untested): in Task Scheduler, a task that runs `<venv python.exe> <project>\pipeline\run.py due`
every 30 minutes, "Start in" the project folder, "Run whether user is logged on or not".
Linux: a cron line `*/30 * * * * <python> <project>/pipeline/run.py due`.

## Run by hand

    ~/.newsintel_venv/bin/python pipeline/run.py daily              # today
    ~/.newsintel_venv/bin/python pipeline/run.py weekly --week 2026-10-26
    ~/.newsintel_venv/bin/python pipeline/run.py due

`--force` redoes a day or week; `--data-dir DIR` writes elsewhere (testing); `--sources "Evertiq" "SK hynix"
--max-checks 15` limits a test to a few sources.

## How long the daily runs take

    ~/.newsintel_venv/bin/python -c "import pandas as pd; print(pd.read_csv('pipeline_data/state/daily_run_log.csv').filter(regex='run_date|status|duration|minutes_').to_string())"

## Checking for duplicates

Every daily run, after the articles are acquired, compares each one with the articles of the 7 days before
(`duplicate_lookback_days`: earlier daily runs and `state/prior_articles.csv`) by source, final and canonical URL; duplicates go to that day's
`duplicates_removed.csv`, the others to `articles.csv`. To add a manual notebook run to the earlier articles:

    ~/.newsintel_venv/bin/python pipeline/import_prior_articles.py v7/web_pipeline_output

The registries can also be checked as a whole:

    ~/.newsintel_venv/bin/python pipeline/check_duplicates.py

Reports pages registered twice, articles saved twice (same canonical or source URL, or saved on two days), and
the same title from the same source under different URLs; writes `state/duplicate_check.csv`.

## Files (`pipeline_data/`)

| Path | Content |
| --- | --- |
| `state/seen_url_registry.csv` | Every page checked (source, final and canonical URL), so it is not checked again; pages that got no answer (network error) are not registered: a run repeated the same day checks them again, then they go on the retry list |
| `state/retry_pages.csv` | Retry list (2026-11-28): one row per page that got no answer in a day's last run, with the start of that run's publication window, its candidate row, `status` (PENDING, CHECKED, GIVEN_UP), `attempts` and `result`. The next daily runs check these pages with a window from that start to the run date, for up to 3 days (`RETRY_MAX_RUNS` in `newsintel/daily.py`); the pass writes its own 00I, 00J, manifest and 01 to `daily/<run date>/retry_<failed run date>/`. Test: `Spec/tests/test_retry_pages.py` (`--live` also runs one real daily job in a temporary folder) |
| `state/article_registry.csv` | One row per article: first seen, publication date, status (COLLECTED, PACKAGED, DROPPED_TOO_OLD, DUPLICATE, NOT_ARTICLE, OUT_OF_SCOPE), reporting week, late flag |
| `state/daily_run_log.csv`, `state/weekly_run_log.csv` | One row per run: counts, status, error; daily rows also `duration_minutes` and `minutes_setup` / `_discovery` / `_checking` / `_acquisition` / `_saving`, and on a day with retried pages `retried_pages` / `_passed` / `_answered` / `_given_up` / `_still_pending`, `minutes_retry`, `retry_error` |
| `state/onedrive_copy_log.csv` | One row per attempt to copy a Power BI file to OneDrive: week, file, status, detail, folder, time |
| `state/llm_run_log.csv`, `state/step4_run_log.csv`, `state/alerts_sent.csv` | Phase 2: one row per LLM extraction (requests, input, cached, output, reasoning and total tokens, failed chunks, minutes) and per Step 4 run (checks, event-text tokens, actions); one row per alert (sent or not, and why) |
| `state/checkpoint_decisions.csv`, `state/approved_inputs.json` | Weekly Checkpoint 1 decisions; hashes of the masters used by the last packaged week (check H2, rewritten every week) |
| `state/prior_articles.csv` | Articles of manual notebook runs (v7 since 2026-10-29), compared with by the daily duplicate check when published in its 7 days |
| `daily/YYYY-MM-DD/` | 00G, 00I, 00J, manifest, `articles.csv` (text of the articles kept), `duplicates_removed.csv` (articles removed as duplicates, with what each duplicates); 00H compressed |
| `weekly/YYYY-Www/` | 01, 02, minimal 00I, manifest, `checks_<run>.csv`, `lineage_removed.csv` when check H1 removed articles; phase 2 outputs (see below) |
| `logs/` | One log per job and day; `launchd.*.log` from the scheduler |

## Phase 2: LLM extraction and Step 4 (2026-11-09)

On (`[phase2] enabled = true` in `config.toml`), `due` runs `llm` and then `step4` for the week just packaged.
The OpenAI key is read from `api_key_file` (default `~/.openai_api_key`) into the job's environment only.
Every week is paid without asking (owner's decision 2026-11-09); there is no token limit yet: the tokens of every
week are collected in `state/llm_run_log.csv` (and the event texts in `state/step4_run_log.csv`) so that a limit
can be set later (contract 8.2).

Week folder after phase 2 (the layout of 2026-W44):

    weekly/2026-W45/
      01, 02, 00I, run_manifest_discovery.json, checks_<run>.csv, DONE.json    the package (DONE.json stays here)
      2026-W45-LLM-Output/      package copy + 03B, 03B log, 03C, 03D (the run folder Step 4 reads)
      contract_tables/          Step 4 tables, checks/auto_checks.csv, checks/Review_List_<week>.xlsx, event texts
      Step4_Review_<Monday>.xlsx                                                the Power BI file
      LLM_DONE.json, STEP4_DONE.json                                            markers (keep them here)

**When a step fails** it writes `LLM_FAILED.json` or `STEP4_FAILED.json`, sends one alert and is not tried again,
so the API is not paid twice and the log does not fill every 30 minutes. The daily runs and later weeks go on as
usual. To try again: fix the cause, then delete the `*_FAILED.json` file (the next `due` call runs the step; only
for the week just packaged) or run it by hand:

    ~/.newsintel_venv/bin/python pipeline/run.py llm --week 2026-11-02      # paid again
    ~/.newsintel_venv/bin/python pipeline/run.py step4 --week 2026-11-02    # the LLM output is reused

A folder of an earlier attempt is kept as `..._before_<time>`, never deleted. Some failed API requests inside
Cell 17 do not stop the step: Step 4 goes on without those chunks and the weekly summary names them.

No check of the weekly package makes the week wait for a person (2026-11-20). Check H1 (lineage) removes an article
seen twice, without source, without saved text or with the canonical URL of an earlier article, and a chunk without
its article, before extraction; they are listed in `lineage_removed.csv` (registry status `DROPPED_LINEAGE`) and in
the weekly summary. Until 2026-11-20 such a week waited for a person (`PENDING_REVIEW`, `pending_<week>.json`).

### OneDrive copy (2026-11-16)

The last step of `step4`. When the Power BI file check passes, `Step4_Review_<Monday>.xlsx` is copied into
`[paths] onedrive_dir`: a folder on this computer that the OneDrive app syncs and that Power BI reads. The pipeline
holds no Microsoft account; the OneDrive app must be installed, signed in and syncing that folder.

| Result (`onedrive_copy` in `STEP4_DONE.json`) | Meaning | Weekly summary says |
| --- | --- | --- |
| `COPIED` | The file is in the folder and identical to the week's file | ready |
| `ALREADY_THERE` | The same file was already there; nothing written | ready |
| `NOT_CONFIGURED` | `onedrive_dir` is empty; nothing copied | ready (noted for information) |
| `SKIPPED_CHECK_FAILED` | The Power BI file check failed; not copied | NOT delivered |
| `FOLDER_MISSING` | The folder is not on this computer (OneDrive signed out, folder renamed or not synced) | NOT delivered |
| `EXISTS_DIFFERENT` | A different file of the same name is there; it is never overwritten | NOT delivered |
| `COPY_FAILED` | An error while writing (no permission, disk, the week's file missing) | NOT delivered |

A copy problem never fails Step 4 and is not tried again by the scheduler. Fix the cause, then:

    ~/.newsintel_venv/bin/python pipeline/run.py onedrive --week 2026-11-09 --dry-run   # says what would happen
    ~/.newsintel_venv/bin/python pipeline/run.py onedrive --week 2026-11-09             # checks the file, copies it

`--week` is the Monday the reporting week starts (the file is named after the Monday that follows it). To replace a
file in OneDrive, first move or rename it there by hand. A failed level 1 check does not hold the file back; the
weekly summary says that the file was copied. Test, in temporary folders only (no email, no LLM, the real folder is not touched):

    ~/.newsintel_venv/bin/python Spec/tests/test_onedrive_copy.py

macOS: the first time a scheduled job writes into a folder managed by OneDrive, macOS may ask whether Python may
access "files managed by OneDrive". Allow it; if the question was missed, the copy ends as `COPY_FAILED` (the
summary says NOT delivered), and the command above, run from Terminal, copies the file.

By hand in Colab instead (the earlier way): upload `pipeline_data/weekly/YYYY-Www/` to Drive, run Cells 1 and 2,
set `PACKAGE_DIR` in Cell 11B and run it, then Cells 12 to 19, then the scripts of `Spec/step4/README.md`.

## After changing a rule

The weekly run does not run the rule regression test (it checks the code, not the week's data). After changing a
rule in the notebook or in `Spec/step4/`, run it by hand; it calls no API and reads no earlier run:

    ~/.newsintel_venv/bin/python Spec/tests/verify_2026-10-30_fixes.py offline     # expect "0 FAIL"

## Email (2026-11-09; redesigned 2026-11-20)

A normal week sends one email, a week that needed a person two. Sent through Gmail SMTP to `[alerts] recipients`;
`state/alerts_sent.csv` records every email, sent or not, and an email already sent is never repeated.

**Weekly summary** (`newsintel/summary.py`), when Step 4 finishes. The subject gives the status:

| Subject ends with | When |
| --- | --- |
| `NOT delivered - action needed` | The file is not in the OneDrive folder (Power BI file check failed, or a copy problem above) |
| `ready - N items to check` | A level 1 check of A2, B1-B4 failed; more than 5% of the chunks sent were not extracted; more than 5% of the articles were removed by H1; two or more daily runs of the week did not finish |
| `ready - no action needed` | None of the above; other warnings are listed "for information" |

The body: the file and when it was copied, a line on the Power BI refresh (`powerbi_refresh_note`), the week's
articles, chunks, records, events, top events and actions against the week before, each category's lean, run times
and tokens (with a cost when `[phase2] usd_per_million_tokens` is set), daily runs finished, then the information
list. Every item is written for a reader who does not know the check codes; the code follows in brackets. To see
or resend a week's summary:

    ~/.newsintel_venv/bin/python pipeline/run.py summary --week 2026-11-09 --dry-run   # prints it, sends nothing
    ~/.newsintel_venv/bin/python pipeline/run.py summary --week 2026-11-09             # sends it (once per Step 4 run)

**Alerts**, only when the week cannot be built without a person. Each says what happened, what it means for the
report and what to do:

| Alert | Sent |
| --- | --- |
| `<week>: weekly package not built by 14:00 - the week is held` | Once per week, when the package is not built by `[schedule] weekly_alert_time` (14:00) on the weekly day. Before then a failed package is tried again every 30 minutes without email |
| `<week>: LLM extraction failed - the week is held`, `... Step 4 failed ...` | Once per failure; not tried again (see "When a step fails") |
| `daily collection has not finished since <day>` | Once per outage, after two days without a finished daily run. One failed day is tried again every 30 minutes and noted in the summary |
| `scheduled pipeline call failed` | Once a day, when `run.py due` fails before any job (for example a broken setting) |

A job run by hand sends no alert of its own (the error is on screen), except the phase 2 failures and the summary.
A computer that is off or offline sends nothing: if neither the summary nor an alert has arrived 3 hours after the
weekly time, check the computer. Setup, once:

1. In the Google account that will send (`smtp_user` in `config.toml`): turn on 2-Step Verification, then create an
   app password (Google account > Security > App passwords).
2. Save it in a file only you can read, outside the project:

       printf '%s' 'the-16-letter-app-password' > ~/.newsintel_smtp_password && chmod 600 ~/.newsintel_smtp_password

3. Put the sending address in `smtp_user`. Until both are set, emails are recorded as `NOT_SENT` and the jobs
   run as usual.

While a job runs, the computer is kept from idle sleep (`caffeinate -i -w <pid>`, macOS; it ends with the job).

A changed Source Master or Keyword Master (check H2) is a warning only since 2026-11-01: it shows once, in the
first week that uses the new file, and the manifest records which file and hash each week used.

## Past reports: links already known (2026-11-10)

`run_report_sources.py` takes the news links cited in a past report (the "Sources and further reading" pages of
a client's quarterly market report) from a local file and runs them through the same notebook cells and Step 4
scripts as a scheduled week: access check, article text, cleaning, chunks, LLM extraction, Step 4. Website
discovery is skipped. It is separate from the scheduled jobs: it reads and writes nothing under `pipeline_data/`
and sends no email.

    ~/.newsintel_venv/bin/python pipeline/run_report_sources.py "reports/2025 Q2 Market Report.pptx" --name 2025-Q2

| Input file | Links read from |
| --- | --- |
| `.pptx` | slides titled "Sources and further/future reading" (the full report works; `--slides 67-75` or `--slides all` to choose) |
| `.pdf` | pages with that title (`--pages 71-76` or `--pages all`); needs `pypdf` in the environment |
| `.csv`, `.xlsx` | column `url` (optional `title`); without one, every cell that holds a link |
| `.txt` | one link per line |

Options: `--until links|fetch|llm|step4` (stop after a stage; `links` sends no request), `--redo fetch|llm|step4`
(that stage and the ones after it again; `--redo llm` pays again), `--skip-domains` (default `digitimes.com
sharepoint.com`), `--window START END` (the report's period, which sets the reporting weeks Step 4
builds; default: the longest run of publication dates with no gap over 31 days), `--out-root DIR`.

Output, in `report_sources/<name>/`: `00_source_links.csv` (every link and what happened to it), `pages/` (the
saved pages; a rerun does not request them again), `web_pipeline_output/` (00I, 01, 02, 03B-03D, manifest: the
layout of a notebook run), `links_not_processed.csv` (each link that did not become an article, and why),
`contract_tables/`, `Step4_Review_<name>_all_weeks.xlsx` (one workbook for all weeks; the weekly Power BI files
are not made), `SUMMARY.json`, `logs/`.

Rules that differ from a scheduled run (owner's decisions, 2026-11-10): the report's links are the candidates and
their hosts the allowlist; the access check is kept; no scope screen (the scope the screen would give is
recorded in 00I); a page dated after the report's period has changed since it was cited and is not processed
(`DATED_AFTER_PERIOD`), a page dated before it is processed and Step 4's rule for late articles applies; the publication date follows the notebook's rule, a date conflict takes
the first source, a link without any date (or with a date before 2000, an empty timestamp) is not processed;
a cited address that now forwards to another site (the publisher moved) is followed once; Step 4 marks the weeks
as a backfill.

Period: Step 4 drops the records of an article published more than one week before the period starts
(`LATE_TOO_OLD`). When the report cites news from before the default period, set `--window` so that it covers
them, and end it on the report's own date so that pages updated later are not processed. Periods used:
2025-Q1 and 2025-Q2 default; 2025-Q4 `--window 2025-07-28 2025-12-10`; 2026-Q4 `--window 2025-11-10 2026-10-30`
(the PDF was created on 2026-10-30).
