"""Daily discovery (Data Contract v1.4, section 8.4): find new articles, screen them, save their text. No LLM.

Runs the notebook's own cells: 2 (settings), 2A-2B (sources, crawler), 2H-1 to 2H-4 (discovery and
Checkpoint 1 checks), then 3 to 8 (acquire and clean the articles that passed). Around them it adds:
  - a seen-URL registry, so a page is checked once only (only candidates first seen since the last run);
  - a publication window of the last `max_publication_age_days` days, ending today (reporting timezone);
  - a retry list (state/retry_pages.csv, 2026-11-28): a page that got no answer is checked again by the next
    daily runs, judged by a window that starts where the window of the run that failed started, so an article
    published the day before the failed run is not lost when the window moves on;
  - an article registry, with the cleaned text of every new article saved the day it is found;
  - the time each run takes, in total and per stage (minutes_* in daily_run_log.csv);
  - a duplicate check after acquisition: each article is compared with the articles saved in the
    `duplicate_lookback_days` days before (daily runs, and manual runs listed in state/prior_articles.csv);
    duplicates are removed and listed in duplicates_removed.csv, the different ones are kept in articles.csv.
"""
import gzip
import json
import shutil
import time
import traceback
from datetime import date, timedelta

import pandas as pd

from .common import append_table, local_now, now_utc, read_table
from .nbrunner import NotebookRunner

SEEN_COLUMNS = ["url", "first_seen_utc", "run_date", "daily_run_id", "checkpoint_status"]
NETWORK_ERROR_SHARE = 0.2     # more than this share of checked pages without an answer = network outage
MAX_ATTEMPTS = 6              # runs of one day before it is marked done anyway
# Retry list (2026-11-28): pages that got no answer, checked again by later daily runs with the window of the failed run.
RETRY_COLUMNS = ["url", "failed_run_date", "window_start", "daily_run_id", "source_id", "source_name", "candidate",
                 "status", "attempts", "last_run_date", "result"]
RETRY_MAX_RUNS = 3            # later daily runs (days) that check a page again before it is given up
ACQUIRE_MARKERS = ("checkpoint_pass = df_candidate_article_registry", "def extract_date_from_url",
                   "def fetch_web_article", "acquisition_failures = []", "def clean_article_text",
                   "result = clean_article_text(article")
PRIOR_COLUMNS = ["url", "origin", "article_id", "publication_date", "title"]
DUPLICATE_COLUMNS = ["run_date", "daily_run_id", "candidate_id", "source_name", "title", "publication_date",
                     "source_url", "canonical_url", "matched_url", "duplicate_of", "duplicate_origin"]

ARTICLE_COLUMNS = [
    "daily_article_id", "run_date", "daily_run_id", "first_seen_utc", "source_id", "source_name", "candidate_id",
    "source_url", "final_url", "canonical_url", "title", "publication_date", "date_source", "scope_relevance",
    "text_length", "cleaned_length", "status", "reporting_week", "weekly_run_id", "package_article_id", "late",
]


def run_daily(cfg, day=None, sources=None, max_checks=None, force=False):
    started = now_utc()
    day = day or local_now(cfg).date()
    out = cfg.daily_dir(day)
    done_flag = out / "DONE.json"
    if done_flag.exists() and not force:
        print(f"Daily discovery for {day} already done ({done_flag}).")
        return json.loads(done_flag.read_text())
    seen_path = cfg.state_dir / "seen_url_registry.csv"
    articles_path = cfg.state_dir / "article_registry.csv"
    retry_path = cfg.state_dir / "retry_pages.csv"
    summary = {"run_date": day.isoformat(), "started_utc": started.isoformat(), "status": "FAILED"}
    clock = [time.monotonic()]

    def lap(stage):          # minutes since the previous stage ended
        now = time.monotonic()
        summary[f"minutes_{stage}"] = round((now - clock[0]) / 60, 1)
        clock[0] = now

    try:
        nb = NotebookRunner(cfg.notebook)
        start = day - timedelta(days=cfg.max_age_days)
        nb.run("MODEL_NAME = ", regex={
            r'^OUTPUT_DIR = Path\(.*\)$': f"OUTPUT_DIR = Path({str(out)!r})",
            r'^SOURCE_MASTER_PATH = Path\(.*$': f"SOURCE_MASTER_PATH = Path({str(cfg.source_master)!r})",
            r'^KEYWORD_MASTER_PATH = Path\(.*$': f"KEYWORD_MASTER_PATH = Path({str(cfg.keyword_master)!r})",
        })
        ns = nb.run("CELL 2A - LOAD APPROVED WEBSITE SEEDS")
        if sources:      # testing only: a subset of the pilot sources
            registry = ns["df_source_registry"]
            ns["df_source_registry"] = registry[registry.source_name.isin(sources)].reset_index(drop=True)
            ns["ALLOWED_HOSTS"] = set(ns["df_source_registry"]["host"])
            ns["ALLOWED_ROOT_DOMAINS"] = {ns["root_domain"](h) for h in ns["ALLOWED_HOSTS"]}
        nb.run("CELL 2B - POLITE CRAWLER")
        lap("setup")
        window = {
            r'^FIXED_WINDOW_START = .*$': f'FIXED_WINDOW_START = "{start.isoformat()}"',
            r'^FIXED_WINDOW_END = .*$': f'FIXED_WINDOW_END = "{day.isoformat()}"',
        }
        if max_checks:
            window[r'^MAX_CANDIDATE_CHECKS_PER_SOURCE = \d+'] = f"MAX_CANDIDATE_CHECKS_PER_SOURCE = {int(max_checks)}"
        nb.run("NEW CELL 2H-1", regex=window)
        run_id = ns["DISCOVERY_RUN_ID"]
        summary["daily_run_id"] = run_id
        nb.run("NEW CELL 2H-2")
        nb.run("NEW CELL 2H-3 - RUN")
        lap("discovery")

        # Only candidates not seen by an earlier daily run (first seen in this run).
        seen = read_table(seen_path, SEEN_COLUMNS)
        seen_urls = set(seen.url)
        candidates = ns["df_candidate_urls"]
        summary["candidates_discovered"] = int(len(candidates))
        # Pages on the retry list (no answer in an earlier day's run) are checked apart, with their own window.
        queue = read_table(retry_path, RETRY_COLUMNS)
        pending = queue[(queue.status == "PENDING") & (queue.failed_run_date < day.isoformat())]
        if len(candidates):
            candidates = candidates[~candidates.candidate_url.isin(seen_urls | set(pending.url))].reset_index(drop=True)
        ns["df_candidate_urls"] = candidates
        summary["candidates_new"] = int(len(candidates))
        print(f"Candidates discovered: {summary['candidates_discovered']}; new since earlier runs: {summary['candidates_new']}")

        nb.run("NEW CELL 2H-3B")
        nb.run("NEW CELL 2H-4 - CHECK CANDIDATE ACCESS")
        lap("checking")
        checked = ns["df_candidate_article_registry"]
        summary["pages_checked"] = int(len(checked))
        summary["passed"] = int((checked.checkpoint_status == "PASS").sum()) if len(checked) else 0
        summary["checkpoint_status_counts"] = checked.checkpoint_status.value_counts().to_dict() if len(checked) else {}
        coverage = ns.get("df_discovery_coverage")
        if coverage is not None and len(coverage):
            summary["sources_with_discovery_error"] = sorted(coverage.loc[coverage.discovery_error.notna(), "source_name"].unique().tolist())
            summary["sources_with_feed_gap"] = sorted(coverage.loc[coverage.feed_window_gap.fillna(False).astype(bool), "source_name"].unique().tolist())

        # Acquire and clean the pages that passed (notebook Cells 3 to 8).
        new_articles = pd.DataFrame()
        if summary["passed"]:
            for marker in ACQUIRE_MARKERS:
                nb.run(marker)
            new_articles = ns["df_web_articles"].copy()
        lap("acquisition")

        # Retry list: the pages that got no answer in an earlier day's run are checked again, each group judged by
        # the window of the run that failed. A problem here never fails the daily run; the pages stay on the list.
        retried = pd.DataFrame(columns=list(checked.columns))
        if len(pending):
            try:
                retried, retry_articles = retry_pages(nb, ns, pending, out, day, run_id)
                new_articles = pd.concat([new_articles, retry_articles], ignore_index=True)
            except Exception as exc:
                summary["retry_error"] = f"{type(exc).__name__}: {exc}"
                traceback.print_exc()
            summary["retried_pages"] = int(len(pending))
            summary["retried_passed"] = int((retried.checkpoint_status == "PASS").sum())
            lap("retry")
        all_checked = pd.concat([checked, retried], ignore_index=True) if len(retried) else checked
        summary["articles_acquired"] = int(len(new_articles))

        # Duplicate check: compare each article with the earlier ones of the last `duplicate_lookback_days`
        # days by source, final and canonical URL; remove the duplicates, keep the different ones.
        registry = read_table(articles_path, ARTICLE_COLUMNS)
        earlier = earlier_articles(cfg, registry, day)
        saved, duplicates = [], []
        if len(new_articles):
            names = all_checked.set_index("candidate_id").source_name
            new_articles["source_name"] = new_articles.candidate_id.map(names)
            keep = []
            for a in new_articles.itertuples():
                urls = [u for u in (a.canonical_url, a.final_url, a.source_url) if isinstance(u, str) and u]
                hit = next((u for u in urls if u in earlier), None)
                if hit:
                    duplicates.append({"run_date": day.isoformat(), "daily_run_id": run_id, "candidate_id": a.candidate_id,
                                       "source_name": a.source_name, "title": a.title, "publication_date": a.publication_date,
                                       "source_url": a.source_url, "canonical_url": a.canonical_url, "matched_url": hit,
                                       "duplicate_of": earlier[hit][0], "duplicate_origin": earlier[hit][1]})
                else:
                    keep.append(a.Index)
                    for u in urls:
                        earlier[u] = (a.candidate_id, "same run")
            new_articles = new_articles.loc[keep].reset_index(drop=True)
            already_today = int(registry.daily_article_id.str.startswith(f"D{day:%Y%m%d}-").sum())   # a second run the same day
            new_articles["daily_article_id"] = [f"D{day:%Y%m%d}-{i:03d}" for i in range(already_today + 1, already_today + len(new_articles) + 1)]
            new_articles["first_seen_utc"] = started.isoformat()
            store = out / "articles.csv"
            (pd.concat([pd.read_csv(store), new_articles], ignore_index=True) if store.exists() else new_articles).to_csv(store, index=False)
            for a in new_articles.itertuples():
                saved.append({
                    "daily_article_id": a.daily_article_id, "run_date": day.isoformat(), "daily_run_id": run_id,
                    "first_seen_utc": a.first_seen_utc, "source_id": a.source_id, "source_name": a.source_name,
                    "candidate_id": a.candidate_id, "source_url": a.source_url, "final_url": a.final_url,
                    "canonical_url": a.canonical_url, "title": a.title, "publication_date": a.publication_date,
                    "date_source": getattr(a, "date_source", ""), "scope_relevance": getattr(a, "scope_relevance", ""),
                    "text_length": a.text_length, "cleaned_length": getattr(a, "cleaned_length", ""),
                    "status": "COLLECTED", "reporting_week": "", "weekly_run_id": "", "package_article_id": "", "late": "",
                })
        append_table(out / "duplicates_removed.csv", duplicates)
        summary["articles_saved"] = len(saved)
        summary["duplicates_removed"] = len(duplicates)

        # Seen registry: every page checked today (final and canonical URLs too), so it is not checked again.
        # A page that got no answer (network error: no connection, DNS failure, timeout) is not registered:
        # a run repeated the same day checks it again, and after the day's last run it goes on the retry list.
        seen_rows = []
        for row in all_checked[all_checked.access_status != "NETWORK_ERROR"].itertuples():
            for url in dict.fromkeys([row.source_url, row.final_url, row.canonical_url]):
                if isinstance(url, str) and url and url not in seen_urls:
                    seen_rows.append({"url": url, "first_seen_utc": started.isoformat(), "run_date": day.isoformat(),
                                      "daily_run_id": run_id, "checkpoint_status": row.checkpoint_status})
                    seen_urls.add(url)
        append_table(seen_path, seen_rows)
        append_table(articles_path, saved)
        lap("saving")

        # The full candidate list is large and only needed for audits: keep it compressed.
        big = out / "00H_candidate_url_registry_discovered.csv"
        if big.exists():
            with open(big, "rb") as src, gzip.open(str(big) + ".gz", "wb") as dst:
                shutil.copyfileobj(src, dst)
            big.unlink()
        # A run in which many pages got no answer had a network outage: it is not marked done, so `due`
        # runs it again in 30 minutes (only the unanswered pages are checked again), up to MAX_ATTEMPTS a day.
        errors = int((checked.access_status == "NETWORK_ERROR").sum()) if len(checked) else 0
        summary["network_errors"] = errors
        attempts = read_table(cfg.state_dir / "daily_run_log.csv")
        attempts = int((attempts.get("run_date", pd.Series(dtype=str)) == day.isoformat()).sum()) + 1 if len(attempts) else 1
        summary["attempt"] = attempts
        if len(checked) and errors / len(checked) > NETWORK_ERROR_SHARE and attempts < MAX_ATTEMPTS:
            summary["status"] = "RETRY_NETWORK"
            print(f"{errors} of {len(checked)} pages got no answer: network outage suspected; the run will be repeated.")
        else:
            summary["status"] = "OK"
        summary.update(update_retry_list(retry_path, queue, pending, retried, checked, candidates, day, run_id,
                                         start, final_run_of_day=summary["status"] == "OK"))
    except Exception as exc:
        summary["error"] = f"{type(exc).__name__}: {exc}"
        traceback.print_exc()
    finally:
        summary["finished_utc"] = now_utc().isoformat()
        summary["duration_minutes"] = round((now_utc() - started).total_seconds() / 60, 1)
        print(f"Duration: {summary['duration_minutes']} min (" + ", ".join(
            f"{k[8:]} {v}" for k, v in summary.items() if k.startswith("minutes_")) + ")")
        append_table(cfg.state_dir / "daily_run_log.csv", [{k: json.dumps(v) if isinstance(v, (dict, list)) else v
                                                           for k, v in summary.items()}])
        if summary["status"] == "OK":
            (out / "DONE.json").write_text(json.dumps(summary, indent=2, default=str))
        print(json.dumps(summary, indent=2, default=str))
    if summary["status"] == "FAILED":
        raise RuntimeError(summary.get("error"))
    return summary


def retry_pages(nb, ns, pending, out, day, run_id):
    """Check again the pages that got no answer in an earlier day's run. The pages of each failed run are checked
    by the notebook's own cell (2H-4) with a publication window from the start of that run's window to today, and
    the ones that pass are acquired and cleaned by Cells 3 to 8. The cells' files (00I, 00J, manifest, 01) go to
    <daily folder>/retry_<failed run date>/, so the day's own files are not replaced.
    Returns (rows checked, articles acquired)."""
    names = ("PUBLICATION_START_DATE", "PUBLICATION_END_DATE", "OUTPUT_DIR", "DISCOVERY_OUTPUT_DIR",
             "UNDATED_STOP_AFTER_OUT_OF_RANGE", "df_candidate_urls", "df_candidate_article_registry",
             "df_discovery_coverage", "run_manifest")
    keep = {name: ns[name] for name in names if name in ns}
    checked_all, articles_all = [], []
    try:
        for failed_run, group in pending.groupby("failed_run_date", sort=True):
            folder = out / f"retry_{failed_run}"
            folder.mkdir(exist_ok=True)
            rows = [json.loads(text) for text in group.candidate]
            for row in rows:
                row["candidate_id"] = f"RTY-{failed_run.replace('-', '')}-{row['candidate_id']}"
                row["run_id"] = run_id
            ns["df_candidate_urls"] = pd.DataFrame(rows)
            ns["OUTPUT_DIR"] = ns["DISCOVERY_OUTPUT_DIR"] = folder
            ns["PUBLICATION_START_DATE"] = date.fromisoformat(group.window_start.min())
            ns["PUBLICATION_END_DATE"] = day
            ns["UNDATED_STOP_AFTER_OUT_OF_RANGE"] = 10 ** 9      # every page on the list is checked
            print(f"Retry list: {len(rows)} page(s) without an answer on {failed_run}; "
                  f"window {ns['PUBLICATION_START_DATE']} to {day}")
            nb.run("NEW CELL 2H-4 - CHECK CANDIDATE ACCESS")
            checked = ns["df_candidate_article_registry"].copy()
            checked_all.append(checked)
            if (checked.checkpoint_status == "PASS").any():
                for marker in ACQUIRE_MARKERS:
                    nb.run(marker)
                articles_all.append(ns["df_web_articles"].copy())
    finally:
        ns.update(keep)
    return (pd.concat(checked_all, ignore_index=True) if checked_all else pd.DataFrame(),
            pd.concat(articles_all, ignore_index=True) if articles_all else pd.DataFrame())


def update_retry_list(path, queue, pending, retried, checked, candidates, day, run_id, window_start, final_run_of_day):
    """Record what the retry pass found and put today's unanswered pages on the list.
    - A retried page that answered leaves the list (CHECKED, with its checkpoint status).
    - One that still gave no answer stays PENDING and counts one attempt per day; after RETRY_MAX_RUNS days it is GIVEN_UP.
    - A page of today's run without an answer is added once the day is done (a run repeated the same day for a
      network outage checks it again first, with the same window)."""
    queue = queue.copy()
    answered = {}
    if len(retried):
        answered = dict(zip(retried.source_url[retried.access_status != "NETWORK_ERROR"],
                            retried.checkpoint_status[retried.access_status != "NETWORK_ERROR"]))
    for index in pending.index:
        url = queue.at[index, "url"]
        if url in answered:
            queue.loc[index, ["status", "result", "last_run_date"]] = ["CHECKED", answered[url], day.isoformat()]
        elif queue.at[index, "last_run_date"] != day.isoformat():
            attempts = int(queue.at[index, "attempts"] or 0) + 1
            queue.loc[index, ["attempts", "last_run_date"]] = [str(attempts), day.isoformat()]
            if attempts >= RETRY_MAX_RUNS:
                queue.loc[index, ["status", "result"]] = ["GIVEN_UP", "NO_ANSWER"]
    added = []
    if final_run_of_day and len(checked):
        known = set(zip(queue.url, queue.failed_run_date))
        rows = candidates.set_index("candidate_url") if len(candidates) else pd.DataFrame()
        for row in checked[checked.access_status == "NETWORK_ERROR"].itertuples():
            if (row.source_url, day.isoformat()) in known or row.source_url not in rows.index:
                continue
            candidate = rows.loc[[row.source_url]].reset_index().iloc[0]
            added.append({"url": row.source_url, "failed_run_date": day.isoformat(), "window_start": window_start.isoformat(),
                          "daily_run_id": run_id, "source_id": row.source_id, "source_name": row.source_name,
                          "candidate": candidate.to_json(), "status": "PENDING", "attempts": "0",
                          "last_run_date": "", "result": ""})
    if len(pending) or added:
        pd.concat([queue, pd.DataFrame(added, columns=RETRY_COLUMNS)], ignore_index=True).to_csv(path, index=False)
    result = {"retry_list_added": len(added)} if added else {}
    if len(pending):
        now = queue.loc[pending.index]
        result.update({"retried_answered": int((now.status == "CHECKED").sum()),
                       "retried_given_up": int((now.status == "GIVEN_UP").sum()),
                       "retried_still_pending": int((now.status == "PENDING").sum())})
    return result


def earlier_articles(cfg, registry, day):
    """URL -> (article id, origin) for the articles of the lookback days: daily runs from `day` minus
    `duplicate_lookback_days` to `day` (a rerun of the same day included), manual-run articles published
    in that span (or without a date)."""
    since = (day - timedelta(days=cfg.duplicate_lookback_days)).isoformat()
    earlier = {}
    prior = read_table(cfg.state_dir / "prior_articles.csv", PRIOR_COLUMNS)
    for r in prior[(prior.publication_date == "") | (prior.publication_date.str[:10] >= since)].itertuples():
        earlier.setdefault(r.url, (r.article_id, r.origin))
    for r in registry[registry.run_date.between(since, day.isoformat())].itertuples():
        for u in (r.source_url, r.final_url, r.canonical_url):
            if u:
                earlier.setdefault(u, (r.daily_article_id, f"daily {r.run_date}"))
    return earlier
