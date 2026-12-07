"""Test of the retry list of the daily job (pipeline/newsintel/daily.py, built 2026-11-28; Data Contract v1.4, section 8.4).

Usage: python Spec/tests/test_retry_pages.py           the list's rules, with made-up rows (no network)
       python Spec/tests/test_retry_pages.py --live    also one real daily run in a temporary data folder

The rule tested: a page that got no answer is checked again by the next daily runs, judged by a publication window
that starts where the window of the run that failed started.
--live runs `run.py daily` for three sources (at most 3 new pages each) with a temporary data folder whose retry list
holds the six pages that got no answer on 2026-11-25. Nothing in pipeline_data is read or written except the
candidate list of that day (read), no email is sent and no LLM is called. It visits public pages only, as the
daily job does. Prints one row per check and exits with 1 when any check fails.
"""
import shutil
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

import pandas as pd

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT / "pipeline"))
from newsintel.common import Config, local_now, read_table                              # noqa: E402
from newsintel.daily import RETRY_COLUMNS, RETRY_MAX_RUNS, update_retry_list           # noqa: E402

results = []


def check(code, what, ok, detail=""):
    results.append((code, "PASS" if ok else "FAIL", what, str(detail)))
    print(f"{code:4} {'PASS' if ok else 'FAIL'}  {what}" + (f"  [{detail}]" if detail and not ok else ""))


def frame(rows, columns):
    return pd.DataFrame(rows, columns=columns)


CHECKED = ["candidate_id", "source_id", "source_name", "source_url", "access_status", "checkpoint_status"]
CANDIDATE = ["candidate_url", "candidate_id", "source_id", "source_name", "publication_date_hint"]


def rules():
    """The list's rules with made-up rows."""
    work = Path(tempfile.mkdtemp(prefix="newsintel_retry_rules_"))
    path = work / "retry_pages.csv"
    day1, day2, day3, day4 = date(2026, 1, 5), date(2026, 1, 6), date(2026, 1, 7), date(2026, 1, 8)
    candidates = frame([["https://a.test/1", "CAN00001", "S1", "A", None], ["https://a.test/2", "CAN00002", "S1", "A", "2026-01-04"],
                        ["https://a.test/3", "CAN00003", "S1", "A", None]], CANDIDATE)
    checked = frame([["CAN00001", "S1", "A", "https://a.test/1", "NETWORK_ERROR", "EXCLUDE_PUBLIC_ACCESS"],
                     ["CAN00002", "S1", "A", "https://a.test/2", "NETWORK_ERROR", "EXCLUDE_PUBLIC_ACCESS"],
                     ["CAN00003", "S1", "A", "https://a.test/3", "ACCESSIBLE", "PASS"]], CHECKED)
    empty = read_table(path, RETRY_COLUMNS)
    none = empty[empty.status == "PENDING"]

    # T1: a run that will be repeated the same day (network outage) adds nothing.
    out = update_retry_list(path, empty, none, pd.DataFrame(), checked, candidates, day1, "run1", date(2026, 1, 4), False)
    check("T1", "a run to be repeated the same day adds nothing to the list", not path.exists() and out == {}, out)

    # T2: the day's last run adds the unanswered pages, with the failed run's window start and the candidate row.
    out = update_retry_list(path, empty, none, pd.DataFrame(), checked, candidates, day1, "run1", date(2026, 1, 4), True)
    queue = read_table(path, RETRY_COLUMNS)
    ok = (len(queue) == 2 and set(queue.url) == {"https://a.test/1", "https://a.test/2"} and set(queue.status) == {"PENDING"}
          and set(queue.window_start) == {"2026-01-04"} and set(queue.failed_run_date) == {"2026-01-05"}
          and out == {"retry_list_added": 2} and '"candidate_id":"CAN00002"' in queue.candidate.iloc[1])
    check("T2", "the day's last run adds the 2 unanswered pages (not the answered one)", ok, queue.to_dict("records"))

    # T3: the same day's pages are not retried the same day (only failed_run_date before the run day is pending).
    pending = queue[(queue.status == "PENDING") & (queue.failed_run_date < day1.isoformat())]
    check("T3", "pages are not on the retry pass of the day they failed", len(pending) == 0, len(pending))

    # T4: next day, one page answers (out of scope) and one still does not.
    pending = queue[(queue.status == "PENDING") & (queue.failed_run_date < day2.isoformat())]
    retried = frame([["RTY-20260105-CAN00001", "S1", "A", "https://a.test/1", "ACCESSIBLE", "EXCLUDE_OUT_OF_SCOPE"],
                     ["RTY-20260105-CAN00002", "S1", "A", "https://a.test/2", "NETWORK_ERROR", "EXCLUDE_PUBLIC_ACCESS"]], CHECKED)
    nothing = frame([], CHECKED)
    out = update_retry_list(path, queue, pending, retried, nothing, frame([], CANDIDATE), day2, "run2", date(2026, 1, 5), True)
    queue = read_table(path, RETRY_COLUMNS).set_index("url")
    ok = (queue.at["https://a.test/1", "status"] == "CHECKED" and queue.at["https://a.test/1", "result"] == "EXCLUDE_OUT_OF_SCOPE"
          and queue.at["https://a.test/2", "status"] == "PENDING" and queue.at["https://a.test/2", "attempts"] == "1"
          and out == {"retried_answered": 1, "retried_given_up": 0, "retried_still_pending": 1})
    check("T4", "an answered page leaves the list with its result; an unanswered one stays, 1 attempt", ok, out)

    # T5: a second run the same day (outage rerun) does not count a second attempt.
    queue = read_table(path, RETRY_COLUMNS)
    pending = queue[(queue.status == "PENDING") & (queue.failed_run_date < day2.isoformat())]
    update_retry_list(path, queue, pending, retried.iloc[1:], nothing, frame([], CANDIDATE), day2, "run2b", date(2026, 1, 5), True)
    queue = read_table(path, RETRY_COLUMNS)
    check("T5", "a second run the same day counts no second attempt",
          queue.set_index("url").at["https://a.test/2", "attempts"] == "1", queue.attempts.tolist())

    # T6: after RETRY_MAX_RUNS days without an answer the page is given up and no longer pending.
    for day in (day3, day4):
        queue = read_table(path, RETRY_COLUMNS)
        pending = queue[(queue.status == "PENDING") & (queue.failed_run_date < day.isoformat())]
        out = update_retry_list(path, queue, pending, retried.iloc[1:], nothing, frame([], CANDIDATE), day, "runN",
                                date(2026, 1, 6), True)
    queue = read_table(path, RETRY_COLUMNS).set_index("url")
    ok = (RETRY_MAX_RUNS == 3 and queue.at["https://a.test/2", "status"] == "GIVEN_UP"
          and queue.at["https://a.test/2", "attempts"] == "3" and out.get("retried_given_up") == 1)
    check("T6", f"given up after {RETRY_MAX_RUNS} days without an answer", ok, queue.loc["https://a.test/2"].to_dict())

    # T7: the same page failing again on a later day is a new row, not a duplicate of the day it is already listed for.
    queue = read_table(path, RETRY_COLUMNS)
    none = queue[queue.status == "NONE"]
    for _ in range(2):
        update_retry_list(path, read_table(path, RETRY_COLUMNS), none, pd.DataFrame(), checked.iloc[:1], candidates, day4,
                          "run4", date(2026, 1, 7), True)
    queue = read_table(path, RETRY_COLUMNS)
    rows = queue[(queue.url == "https://a.test/1") & (queue.failed_run_date == day4.isoformat())]
    check("T7", "adding the same page twice for one day keeps one row", len(rows) == 1 and len(queue) == 3, len(queue))
    shutil.rmtree(work, ignore_errors=True)


LIVE_URLS = {   # the pages that got no answer on 2026-11-25: expected result with the window of that run
    "https://www.eenewseurope.com/en/system-check-what-is-your-approach-to-circuit-analysis/": "EXCLUDE_OUT_OF_SCOPE",
    "https://electronics-sourcing.com/2026/11/24/mouser-stocking-wide-selection-of-latest-littelfuse-power-solutions/": "EXCLUDE_OUT_OF_SCOPE",
    "https://electronics-sourcing.com/2026/11/24/north-american-ems-bookings-more-than-double-year-over-year-in-october/": "PASS",
    "https://electronics-sourcing.com/2026/11/24/the-counterfeit-problem-hiding-inside-obsolescence/": "PASS",
    "https://www.electronics.org/news-release/north-american-pcb-industry-posts-strong-year-over-year-growth-october": "PASS",
    "https://www.electronics.org/news-release/north-american-ems-bookings-more-double-year-over-year-october": "PASS",
}
LIVE_SOURCES = ["eeNews Europe", "Electronics Sourcing", "Global Electronics Association (formerly IPC)"]


def live():
    """One real daily run in a temporary data folder, with the six pages of 2026-11-25 on its retry list."""
    cfg = Config()
    failed_dir = cfg.data_dir / "daily" / "2026-11-25"
    found = pd.read_csv(failed_dir / "00H_candidate_url_registry_discovered.csv.gz", low_memory=False)
    found = found[found.candidate_url.isin(LIVE_URLS)]
    if len(found) != len(LIVE_URLS):
        check("L0", "the candidate list of 2026-11-25 holds the six pages", False, len(found))
        return
    data = Path(tempfile.mkdtemp(prefix="newsintel_retry_live_"))
    (data / "state").mkdir()
    pd.DataFrame([{"url": r.candidate_url, "failed_run_date": "2026-11-25", "window_start": "2026-11-24", "daily_run_id": "test",
                   "source_id": r.source_id, "source_name": r.source_name, "candidate": pd.Series(r._asdict()).drop("Index").to_json(),
                   "status": "PENDING", "attempts": "0", "last_run_date": "", "result": ""} for r in found.itertuples()],
                 columns=RETRY_COLUMNS).to_csv(data / "state" / "retry_pages.csv", index=False)
    today = local_now(cfg).date()
    run = subprocess.run([sys.executable, str(PROJECT / "pipeline" / "run.py"), "daily", "--data-dir", str(data),
                          "--sources", *LIVE_SOURCES, "--max-checks", "3"], capture_output=True, text=True)
    day_dir = data / "daily" / today.isoformat()
    check("L1", "the daily run finished (DONE.json written)", (day_dir / "DONE.json").exists(), run.stdout[-1500:] + run.stderr[-800:])
    if not (day_dir / "DONE.json").exists():
        print(f"Kept for inspection: {data}")
        return
    queue = read_table(data / "state" / "retry_pages.csv", RETRY_COLUMNS)
    old = queue[queue.failed_run_date == "2026-11-25"].set_index("url")
    got = {url: old.at[url, "result"] for url in LIVE_URLS}
    check("L2", "the six pages left the list as CHECKED", set(old.status) == {"CHECKED"}, old.status.to_dict())
    check("L3", "each page got the result expected with the window of the failed run (4 PASS, 2 out of scope)", got == LIVE_URLS, got)
    retry_log = pd.read_csv(day_dir / "retry_2026-11-25" / "00I_public_access_and_date_filter_log.csv")
    check("L4", "the retry pass wrote its own 00I with six rows, all dated inside the window",
          len(retry_log) == 6 and set(retry_log.date_status) == {"IN_RANGE"} and set(retry_log.publication_date) == {"2026-11-24"},
          retry_log[["publication_date", "date_status"]].to_dict("records"))
    own_log = pd.read_csv(day_dir / "00I_public_access_and_date_filter_log.csv")
    check("L5", "the day's own 00I does not hold the retried pages", not own_log.source_url.isin(LIVE_URLS).any())
    articles = pd.read_csv(day_dir / "articles.csv")
    registry = read_table(data / "state" / "article_registry.csv")
    passed = {u for u, s in LIVE_URLS.items() if s == "PASS"}
    saved = registry[registry.source_url.isin(passed)]
    ok = (len(saved) == 4 and set(saved.run_date) == {today.isoformat()} and set(saved.status) == {"COLLECTED"}
          and set(saved.publication_date) == {"2026-11-24"} and saved.daily_article_id.isin(articles.daily_article_id).all()
          and articles.daily_article_id.is_unique and registry.daily_article_id.is_unique
          and (articles.set_index("daily_article_id").loc[saved.daily_article_id, "cleaned_text"].str.len() > 500).all())
    check("L6", "the four articles are saved as today's articles with their text and publication date 2026-11-24", ok,
          saved[["daily_article_id", "run_date", "publication_date"]].to_dict("records"))
    seen = read_table(data / "state" / "seen_url_registry.csv")
    check("L7", "all six pages are in the seen-URL registry, so they are not checked again", set(LIVE_URLS) <= set(seen.url))
    log = read_table(data / "state" / "daily_run_log.csv").iloc[-1]
    check("L8", "the run log records the retry pass (6 retried, 4 passed, 6 answered)",
          (log.get("retried_pages"), log.get("retried_passed"), log.get("retried_answered")) == ("6", "4", "6"),
          log.to_dict())
    real = read_table(cfg.state_dir / "retry_pages.csv", RETRY_COLUMNS)
    check("L9", "the real retry list was not touched by the test", "test" not in set(real.daily_run_id))
    shutil.rmtree(data, ignore_errors=True)


if __name__ == "__main__":
    rules()
    if "--live" in sys.argv:
        live()
    failed = [r for r in results if r[1] == "FAIL"]
    print(f"\n{len(results) - len(failed)} of {len(results)} checks passed")
    sys.exit(1 if failed else 0)
