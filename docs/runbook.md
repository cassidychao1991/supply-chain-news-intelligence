# Runbook

How to install, run and maintain the pipeline. This is a shortened public version of the runbook written for the
team that took the pipeline over; the steps that only concerned that handover are left out. The developer's
reference is [pipeline/README.md](../pipeline/README.md).

## 1. Prerequisites

| # | Prerequisite | Why |
|---|---|---|
| P1 | The computer may open the public news sites of the Source Master every day | The daily collection reads those sites |
| P2 | The computer may call the OpenAI API, and the text of public news articles may be sent there | The weekly extraction and the event texts are written by a model |
| P3 | Your own OpenAI account and API key, with access to the model set in the notebook (`MODEL_NAME`) | No key is stored in the project |
| P4 | A computer that stays on, with Python 3.12 and a scheduled task every 30 minutes | The pipeline checks every 30 minutes what is due |
| P5 | A folder that the report tool can read and the pipeline computer can write into | The weekly file is copied there |

Cost: about 1.2 to 1.6 million tokens a week ([cost.md](cost.md)). The pipeline has no spending limit of its own;
set a monthly limit in the API account.

## 2. Install

1. **Project folder.** Clone the repository anywhere. All paths in the settings are relative to it.
2. **Python environment.**

       python3.12 -m venv ~/.newsintel_venv
       ~/.newsintel_venv/bin/python -m pip install -r pipeline/requirements-lock.txt

   `requirements-lock.txt` fixes every package version that was run; `requirements.txt` lists only what the code imports.
3. **Reference tables.** Put your Source Master and Keyword Master in `Key Master/` and their file names in
   `[paths]` of `pipeline/config.toml`. The repository's sample tables show the sheets and columns needed.
4. **Settings in `pipeline/config.toml`.**

   | Setting | Meaning |
   |---|---|
   | `[paths] onedrive_dir` | The local folder the weekly file is copied to; empty copies nothing |
   | `[alerts] smtp_user`, `recipients`, `password_file` | The sending mail account, who receives the emails, and the file that holds its app password |
   | `[alerts] enabled` | `false` runs without email; the emails are then only recorded |
   | `[phase2] enabled`, `api_key_file` | `false` stops the weekly paid steps; the file that holds the API key |
   | `[phase2] usd_per_million_tokens` | Your blended price, so the weekly summary shows the week's cost |
   | `[schedule]` | Daily time, weekly day and time, alert time, reporting timezone |

5. **Files outside the project.** `~/.openai_api_key` (one line, readable only by the account that runs the jobs)
   and, if email is used, `~/.newsintel_smtp_password`. Neither is ever printed, logged or written into the project.
6. **Scheduler.** macOS: `zsh pipeline/schedule/macos/install.sh <path to the environment's python>`. Linux: one cron
   line, `*/30 * * * * <python> <project>/pipeline/run.py due`. Windows: a Task Scheduler task that runs the same
   command every 30 minutes (untested).
7. **First checks.**

       python Spec/tests/verify_2026-10-30_fixes.py offline     # rule test; no API call; expect "0 FAIL"
       python Spec/tests/test_retry_pages.py                    # retry-list rules; no network
       python pipeline/run.py due                               # what the scheduler runs; prints what it did

## 3. What happens each week

| When (reporting timezone) | Job | What it does | Paid |
|---|---|---|---|
| Every day, 06:00 | Daily collection | Visits the news sites, keeps new pages about electronic components published that day or the day before, saves their text. A page that gave no answer is tried again on the next three days | No |
| Monday 07:00, once Monday's daily run is done | Weekly package | Takes the articles of the reporting week (Monday to Sunday before), removes broken records, cuts the articles into parts, runs the package checks | No |
| Right after, about 1 hour | Extraction | The model reads every article part and writes structured facts | Yes |
| Right after, a few minutes | Step 4 | Groups the facts into events, writes their summaries, recommends an action, checks the result, builds `Step4_Review_<Monday>.xlsx` and copies it to the report folder | Small |
| About 08:00 | Summary email | Says whether the file is delivered and whether anything needs a look | No |

The scheduler calls `run.py due` every 30 minutes; a job missed while the computer was off runs at the next call.

Files of one week:

    pipeline_data/weekly/2026-W46/
      package files and checks      the week's articles and article parts, the package checks, DONE.json
      2026-W46-LLM-Output/          the extraction: facts (03B), request log, token use
      contract_tables/              Step 4 tables, checks/auto_checks.csv, checks/Review_List_2026-11-09.xlsx, event texts
      Step4_Review_2026-11-16.xlsx  the weekly file
      LLM_DONE.json, STEP4_DONE.json   markers: the step is done

Two dates name the same week: `--week` and the review list use the Monday the reporting week starts; the weekly
file is named after the Monday that follows it, the day it is built.

What a person does: read the summary email. Optionally, about 15 minutes, open the review list and look at the
sheets Flagged, Drift and Top_Events.

## 4. Emails

| Subject ends with | Meaning | What to do |
|---|---|---|
| `ready - no action needed` | The weekly file is built and in the folder | Nothing |
| `ready - N items to check` | The file is delivered, but something may make its figures wrong or incomplete (a failed check; more than 5% of the article parts without a result; more than 5% of the articles removed; two or more daily runs missed) | Follow "WHAT TO DO" in the email before the report is used |
| `NOT delivered - action needed` | The file is not in the report folder, so the report still shows last week | Fix the folder, then `python pipeline/run.py onedrive --week <Monday the week starts>` |

Alerts are sent only when the week cannot be built without a person: the weekly package not built by 14:00, the
extraction or Step 4 failed, no daily run finished for two days, or the scheduler's call itself failed. A computer
that is off sends nothing, so a missing Monday summary is itself the warning.

## 5. When a step fails

- **Extraction or Step 4 failed.** The step writes `LLM_FAILED.json` or `STEP4_FAILED.json` in the week folder and is
  not tried again by itself, so the API is never paid twice. Read the newest log in `pipeline_data/logs/`, fix the
  cause, then delete the marker (the next scheduler call runs the step) or run it by hand:

      python pipeline/run.py llm --week 2026-11-16      # the extraction; paid again
      python pipeline/run.py step4 --week 2026-11-16    # Step 4; reuses the extraction

- **The weekly package was not built.** The scheduler tries every 30 minutes. It waits for Monday's daily run; if
  that one failed, fix it first.
- **The file was not copied.** Fix the folder, then `python pipeline/run.py onedrive --week 2026-11-16 --dry-run`
  to see what would happen, and the same without `--dry-run` to copy. A file is never overwritten: to replace one,
  move or rename the old one by hand first.
- **Lock.** Only one job runs at a time (`pipeline_data/state/pipeline.lock`). A lock older than 8 hours is treated
  as left over from a crash and ignored.

## 6. Maintenance

- **Source Master** (which news sites are read). The daily collection reads the rows with Pilot Scope = Yes and needs
  the columns `Source`, `Domain`, `Live-feed Priority`, `Access` and `News Entry URLs`. Check a site's terms and
  robots rules before adding it. Try a new source without touching the real data:

      python pipeline/run.py daily --sources "Source name" --max-checks 15 --data-dir /tmp/newsintel_test

- **Keyword Master** (what counts as an electronic-component signal). The daily scope screen and Step 4 both read it.
  Save a change as a new dated edition and put its file name into the settings; the next weekly summary notes the
  new edition. A sharp drop in the facts counted means terms stopped matching.
- **Prompt and rules.** The prompt is in the notebook (`SYSTEM_PROMPT`); the action rules are in
  `Spec/step4/build_tables.py`. Change one thing at a time, then run the rule test (section 2, step 7). Do not rename the
  cell headers the pipeline looks for; a renamed header stops the run with a clear message.
- **Model and price.** The extraction model is `MODEL_NAME` in the notebook; the event-text model is the environment
  variable `OPENAI_MODEL`. A new model changes cost and results: compare one week before switching.

## 7. Known limits

- One computer. When it is off or offline, nothing is collected and no email is sent.
- Public pages only. Blocked or paywalled sources give no news; they are reported in the summary.
- An article longer than 20 parts is not sent to the model.
- A small share of article parts gets no result from the model each week (0% to 0.8% in the weeks run).
- Record ids repeat across weeks; within one weekly file they are unique.
- Windows and Linux are untested.
- No cost limit inside the pipeline.
