"""Weekly package (Data Contract v1.4, sections 2.6 and 8.4). Prepares the LLM run (phase 2, newsintel/phase2.py); calls no LLM.

For the reporting week (Monday to Sunday, reporting timezone) it takes the articles saved by the daily runs
up to and including the Monday after the week (run date, not the time first seen; decided 2026-10-29) that
have not been packaged yet:
  - published in the week                    -> in the package;
  - published up to 7 days before the week   -> in the package as late articles (Step 4 merges or drops them);
  - published earlier                        -> dropped (DROPPED_TOO_OLD);
  - published after the week (the Monday)    -> left for the next week's package.
It writes 01 (articles, numbered WEB001...), 02 (chunks, notebook Cells 9-10), a minimal 00I (source names
for Step 4) and the manifest, then runs the automated Checkpoint 1 checks. No check makes the run wait for a
person (2026-11-20): every week is AUTO_APPROVED and the checks are recorded and reported in the weekly summary email.
H1 (lineage): before the articles are numbered, an article whose source or saved text is missing, or that repeats
an earlier article (same daily article or same canonical URL), is removed (status DROPPED_LINEAGE in the registry,
listed in lineage_removed.csv); a chunk without its article is removed too. Removing only takes data out, so no
count can be inflated and every fact left can be traced to its article and publisher. Until 2026-11-20 a lineage
error made the run wait for a person (PENDING_REVIEW). H2 (Source Master or Keyword Master changed) is a warning
since 2026-11-01: the masters' hashes are recorded after every packaged week, so a change is flagged once, in the
first week that uses the new file, and the manifest names the file and hash each week used.
"""
import json
import statistics
import traceback
import uuid
from datetime import timedelta

import pandas as pd

from .common import append_table, file_hash, monday, now_utc, read_table, week_label
from .daily import ARTICLE_COLUMNS
from .nbrunner import NotebookRunner


def _pub_day(value, cfg):
    stamp = pd.to_datetime(value, errors="coerce", utc=False)
    if pd.isna(stamp):
        return None
    if stamp.tzinfo is not None and len(str(value)) > 10:
        return stamp.tz_convert(cfg.tz).date()
    return stamp.date()


def run_weekly(cfg, week_start=None, force=False):
    started = now_utc()
    week_start = week_start or (monday(started.astimezone(cfg.tz).date()) - timedelta(days=7))
    week_end = week_start + timedelta(days=6)
    label = week_label(week_start)
    out = cfg.weekly_dir(week_start)
    if (out / "DONE.json").exists() and not force:
        print(f"Weekly package {label} already done.")
        return json.loads((out / "DONE.json").read_text())
    last_run = week_start + timedelta(days=7)          # the Monday daily run after the week is included
    run_id = str(uuid.uuid4())
    summary = {"reporting_week": label, "weekly_run_id": run_id, "started_utc": started.isoformat(), "status": "FAILED"}
    reg_path = cfg.state_dir / "article_registry.csv"
    try:
        registry = read_table(reg_path, ARTICLE_COLUMNS)
        pending = registry[(registry.status == "COLLECTED") & (registry.run_date <= last_run.isoformat())].copy()
        pending["pub_day"] = pending.publication_date.map(lambda v: _pub_day(v, cfg))
        pending["group"] = [
            "no_date" if d is None else "current" if week_start <= d <= week_end else
            "late" if week_start - timedelta(days=cfg.late_max_days) <= d < week_start else
            "too_old" if d < week_start else "next_week" for d in pending.pub_day]
        take = pending[pending.group.isin(["current", "late"])].sort_values(["pub_day", "daily_article_id"]).reset_index(drop=True)
        summary.update({k: int((pending.group == k).sum()) for k in ("current", "late", "too_old", "next_week", "no_date")})

        # Article text saved by the daily runs.
        texts = []
        for run_date in sorted(take.run_date.unique()):
            store = cfg.daily_dir(pd.Timestamp(run_date).date()) / "articles.csv"
            texts.append(pd.read_csv(store, dtype=str, keep_default_na=False))
        text = pd.concat(texts, ignore_index=True) if texts else pd.DataFrame(columns=["daily_article_id"])
        articles = take[["daily_article_id", "group", "source_name"]].merge(
            text.drop(columns=[c for c in ("source_name",) if c in text.columns]), on="daily_article_id", how="left")
        articles, removed = remove_broken_lineage(articles)
        if len(removed):
            removed.to_csv(out / "lineage_removed.csv", index=False)
            print(f"H1: {len(removed)} article(s) removed: {removed.reason.value_counts().to_dict()}")
        articles["article_id"] = [f"WEB{i:03d}" for i in range(1, len(articles) + 1)]
        articles["run_id"] = run_id
        articles["late"] = articles.group.eq("late")
        articles["candidate_id"] = articles.daily_article_id      # unique across days; Step 4 joins 00I on it
        articles = articles.drop(columns=["group"])

        # Chunks: notebook Cells 2, 9 and 10, so chunking is the notebook's own.
        nb = NotebookRunner(cfg.notebook)
        ns = nb.run("MODEL_NAME = ", regex={
            r'^OUTPUT_DIR = Path\(.*\)$': f"OUTPUT_DIR = Path({str(out)!r})",
            r'^SOURCE_MASTER_PATH = Path\(.*$': f"SOURCE_MASTER_PATH = Path({str(cfg.source_master)!r})",
            r'^KEYWORD_MASTER_PATH = Path\(.*$': f"KEYWORD_MASTER_PATH = Path({str(cfg.keyword_master)!r})",
        })
        for column in ("cleaned_text", "title", "source", "source_url", "publication_date"):
            articles[column] = articles[column].fillna("")
        articles.to_csv(out / "01_web_articles_staging.csv", index=False)
        ns["df_web_articles"] = articles
        manifest = {"run_id": run_id}
        ns["run_manifest"] = manifest
        nb.run("def chunk_article_text")
        if len(articles):
            nb.run("all_chunk_records = []")
            chunks_all = ns["df_web_chunks_all"]
        else:
            chunks_all = pd.DataFrame(columns=["chunk_id", "article_id", "chunk_text"])
            chunks_all.to_csv(out / "02_web_chunks.csv", index=False)
        held = sorted(manifest.get("articles_held_too_long", []), key=str)
        orphans = int((~chunks_all.article_id.isin(articles.article_id)).sum()) if len(chunks_all) else 0
        if orphans:                                     # H1: a chunk without its article is not sent
            chunks_all = chunks_all[chunks_all.article_id.isin(articles.article_id)].reset_index(drop=True)
            chunks_all.to_csv(out / "02_web_chunks.csv", index=False)
            print(f"H1: {orphans} chunk(s) without an article removed")

        # Minimal 00I: the source name of each article's candidate, which Step 4 reads.
        pd.DataFrame({
            "candidate_id": articles.candidate_id, "source_id": articles.get("source_id"), "source_name": articles.source_name,
            "source_url": articles.source_url, "final_url": articles.get("final_url"), "canonical_url": articles.get("canonical_url"),
            "publication_date": articles.publication_date, "date_source": articles.get("date_source"),
            "checkpoint_status": "PASS",
        }).to_csv(out / "00I_public_access_and_date_filter_log.csv", index=False)

        # Pre-run token estimate (C1), as notebook Cell 17A counts it.
        token_estimate = None
        if len(chunks_all):
            nb.run("class IntelligenceRecord(BaseModel)")
            nb.run('SYSTEM_PROMPT = """')
            nb.run("def build_batch_prompt")
            import tiktoken
            enc = tiktoken.get_encoding("o200k_base")
            sendable = chunks_all[~chunks_all.article_id.isin([h["article_id"] for h in held])]
            system = len(enc.encode(ns["SYSTEM_PROMPT"]))
            size = ns["CHUNKS_PER_REQUEST"]
            token_estimate = sum(system + len(enc.encode(ns["build_batch_prompt"](sendable.iloc[i:i + size])))
                                 for i in range(0, len(sendable), size))

        checks, decision = checkpoint_checks(cfg, label, run_id, articles, chunks_all, held, token_estimate, week_start,
                                             removed=removed, orphan_chunks=orphans)
        pd.DataFrame(checks).to_csv(out / f"checks_{run_id}.csv", index=False)
        failed = [c["check"] for c in checks if c["result"] == "FAIL"]
        warnings = [c["check"] for c in checks if c["result"] == "WARN"]
        append_table(cfg.state_dir / "checkpoint_decisions.csv", [{
            "reporting_week": label, "weekly_run_id": run_id, "decision": decision,
            "decided_by": "auto" if decision == "AUTO_APPROVED" else "", "decided_at_utc": now_utc().isoformat(),
            "failed_checks": "; ".join(failed), "warnings": "; ".join(warnings), "token_estimate": token_estimate,
            "articles": len(articles), "late_articles": int(articles.late.sum()), "notes": "",
        }])
        # H2 baseline (2026-11-01): the masters this week used, recorded whatever the decision, so a changed
        # master is flagged once and not every week after it.
        (cfg.state_dir / "approved_inputs.json").write_text(json.dumps({
            "source_master": file_hash(cfg.source_master), "keyword_master": file_hash(cfg.keyword_master),
            "recorded_week": label}, indent=2))

        manifest.update({
            "run_id": run_id, "created_at_utc": started.isoformat(), "contract_version": "Data Contract v1.4",
            "notebook_version": ns.get("NOTEBOOK_VERSION"), "pipeline_phase": "1 (package only; no LLM)",
            "reporting_week": label, "publication_start_date": week_start.isoformat(), "publication_end_date": week_end.isoformat(),
            "collection_last_run_date": last_run.isoformat(), "reporting_timezone": str(cfg.tz),
            "source_master_path": str(cfg.source_master), "source_master_hash": file_hash(cfg.source_master),
            "keyword_master_path": str(cfg.keyword_master), "keyword_master_hash": file_hash(cfg.keyword_master),
            "articles": int(len(articles)), "late_articles": int(articles.late.sum()), "chunks": int(len(chunks_all)),
            "articles_held_too_long": held, "token_estimate": token_estimate,
            "lineage_removed": int(len(removed)), "lineage_removed_chunks": orphans,
            "checkpoint_reviewer": "auto" if decision == "AUTO_APPROVED" else None, "checkpoint_decision": decision,
            "checkpoint_decided_at": now_utc().isoformat() if decision == "AUTO_APPROVED" else None,
            "failed_checks": failed, "warnings": warnings, "schema_versions": {"03B_web_intelligence_raw_openai.csv": ns.get("SCHEMA_VERSION_03B")},
        })
        (out / "run_manifest_discovery.json").write_text(json.dumps(manifest, indent=2, default=str))

        # Registry: packaged articles leave the queue; too-old ones and those removed by H1 are dropped.
        idx = registry.daily_article_id.isin(articles.daily_article_id)
        package_id = dict(zip(articles.daily_article_id, articles.article_id))
        late = dict(zip(articles.daily_article_id, articles.late))
        registry.loc[idx, "status"] = "PACKAGED"
        registry.loc[idx, "reporting_week"] = label
        registry.loc[idx, "weekly_run_id"] = run_id
        registry.loc[idx, "package_article_id"] = registry.loc[idx, "daily_article_id"].map(package_id)
        registry.loc[idx, "late"] = registry.loc[idx, "daily_article_id"].map(late).astype(str)
        too_old = registry.daily_article_id.isin(pending.daily_article_id[pending.group == "too_old"])
        registry.loc[too_old, "status"] = "DROPPED_TOO_OLD"
        broken = registry.daily_article_id.isin(set(removed.daily_article_id) - set(articles.daily_article_id))
        registry.loc[broken, ["status", "reporting_week", "weekly_run_id"]] = ["DROPPED_LINEAGE", label, run_id]
        registry.to_csv(reg_path, index=False)
        summary.update({"articles": int(len(articles)), "chunks": int(len(chunks_all)), "held_too_long": len(held),
                        "lineage_removed": int(len(removed)), "lineage_removed_chunks": orphans,
                        "token_estimate": token_estimate, "decision": decision, "failed_checks": failed,
                        "warnings": warnings, "status": "OK"})
    except Exception as exc:
        summary["error"] = f"{type(exc).__name__}: {exc}"
        traceback.print_exc()
    finally:
        summary["finished_utc"] = now_utc().isoformat()
        append_table(cfg.state_dir / "weekly_run_log.csv", [{k: json.dumps(v) if isinstance(v, (dict, list)) else v
                                                            for k, v in summary.items()}])
        if summary["status"] == "OK":
            (out / "DONE.json").write_text(json.dumps(summary, indent=2, default=str))
        print(json.dumps(summary, indent=2, default=str))
    if summary["status"] != "OK":
        raise RuntimeError(summary.get("error"))
    return summary


def remove_broken_lineage(articles):
    """H1 (2026-11-20): take out the articles whose lineage is broken. Returns (kept, removed).

    In this order, one reason per article: the same daily article twice, no source, no saved text, the same
    canonical URL as an earlier article that is kept (the first one by publication day and daily id stays).
    """
    articles = articles.reset_index(drop=True)
    reason = pd.Series("", index=articles.index, dtype=object)

    def blank(column):
        values = articles[column] if column in articles else pd.Series(pd.NA, index=articles.index)
        return values.isna() | (values.astype(str).str.strip() == "")

    def mark(mask, why):
        reason[mask & (reason == "")] = why

    mark(articles.daily_article_id.duplicated(), "same daily article twice")
    mark(blank("source_name"), "no source")
    mark(blank("cleaned_text"), "no saved text")
    if "canonical_url" in articles:
        kept = (reason == "") & ~blank("canonical_url")
        repeat = articles.canonical_url[kept].duplicated()
        mark(pd.Series(articles.index.isin(repeat[repeat].index), index=articles.index),
             "same canonical_url as an earlier article")
    drop = reason != ""
    columns = [c for c in ("daily_article_id", "source_name", "title", "publication_date", "canonical_url") if c in articles]
    removed = articles.loc[drop, columns].assign(reason=reason[drop]).reset_index(drop=True)
    return articles[~drop].reset_index(drop=True), removed


def checkpoint_checks(cfg, label, run_id, articles, chunks, held, token_estimate, week_start, removed=None,
                      orphan_chunks=0):
    """Section 2.6 automated weekly mode. Returns (rows, decision); the decision is always AUTO_APPROVED (2026-11-20)."""
    rows = []

    def add(check, value, threshold, result, detail="", effect="record only"):
        rows.append({"reporting_week": label, "weekly_run_id": run_id, "check": check, "value": value,
                     "threshold": threshold, "result": result, "detail": detail, "effect": effect})

    # H1 lineage: unique ids and URLs, every article has a source, every chunk belongs to an article. The broken rows
    # were removed before this check (remove_broken_lineage); a problem still found here is a code error.
    problems = []
    if articles.article_id.duplicated().any():
        problems.append("duplicate article_id")
    canonical = articles.canonical_url.replace("", pd.NA).dropna()
    if canonical.duplicated().any():
        problems.append("two articles share a canonical_url")
    if articles.source_name.isna().any() or (articles.source_name == "").any():
        problems.append("article without source")
    if articles.cleaned_text.isna().any() or (articles.cleaned_text == "").any():
        problems.append("article without saved text")
    if len(chunks) and not set(chunks.article_id) <= set(articles.article_id):
        problems.append("chunk without article")
    removed = removed if removed is not None else pd.DataFrame(columns=["reason"])
    taken_out = len(removed) + int(orphan_chunks)
    if problems:
        add("H1 lineage errors", len(problems), 0, "FAIL", "; ".join(problems), "recorded; reported in the weekly summary")
    else:
        reasons = "; ".join(f"{n} {why}" for why, n in removed.reason.value_counts().items())
        reasons += f"{'; ' if reasons else ''}{orphan_chunks} chunk(s) without article" if orphan_chunks else ""
        add("H1 lineage errors", taken_out, 0, "WARN" if taken_out else "PASS", reasons,
            "removed automatically; the run goes on")

    # H2 Source Master or Keyword Master changed since the last packaged week (the first run sets the baseline).
    # A warning only since 2026-11-01: a new edition is a deliberate change, so it is flagged, not held.
    approved_file = cfg.state_dir / "approved_inputs.json"
    now_hashes = {"source_master": file_hash(cfg.source_master), "keyword_master": file_hash(cfg.keyword_master)}
    if approved_file.exists():
        before = json.loads(approved_file.read_text())
        changed = [k for k in now_hashes if before.get(k) != now_hashes[k]]
        last = before.get("recorded_week") or before.get("approved_week")
        add("H2 masters changed", ", ".join(changed) or "none", "none", "WARN" if changed else "PASS",
            f"compared with week {last}; now {cfg.keyword_master.name}" if changed else f"compared with week {last}")
    else:
        add("H2 masters changed", "first run", "none", "PASS", "baseline recorded")

    add("C2 articles held as too long", len(held), 0, "WARN" if held else "PASS",
        "; ".join(f"{h['article_id']} ({h['chunks']} chunks)" for h in held), "article skipped automatically")
    budget = int(cfg.weekly.get("token_budget", 350000))
    add("C1 token estimate", token_estimate, budget, "WARN" if token_estimate and token_estimate > budget else "PASS")

    # V1 weekly volume against the last four packages; S1 sources that went silent; W1/W2 concentration.
    history = read_table(cfg.state_dir / "weekly_run_log.csv")
    history = history[history.get("status", pd.Series(dtype=str)) == "OK"].tail(4) if len(history) else history
    counts = [int(float(x)) for x in history.get("articles", []) if str(x) not in ("", "nan")]
    current = int((~articles.late).sum())
    if len(counts) >= 4:
        median = statistics.median(counts)
        low, high = 0.5 * median, 2 * median
    else:
        low, high = cfg.weekly.get("low_pass_count", 20), cfg.weekly.get("high_pass_count", 100)
    add("V1 articles this week", current, f"{low:g}-{high:g}", "PASS" if low <= current <= high else "WARN")

    registry = read_table(cfg.state_dir / "article_registry.csv")
    packaged = registry[registry.status == "PACKAGED"]
    per_week = packaged.groupby(["reporting_week", "source_name"]).size().unstack(fill_value=0) if len(packaged) else pd.DataFrame()
    this_week = articles.source_name.value_counts()
    usual = int(cfg.weekly.get("source_usual_min", 3))
    silent = [s for s in per_week.columns if per_week[s].tail(4).median() >= usual and this_week.get(s, 0) == 0] if len(per_week) else []
    add("S1 sources that went silent", len(silent), 0, "WARN" if silent else "PASS", "; ".join(silent))
    share = (this_week.max() / this_week.sum()) if len(this_week) else 0
    add("W1 largest source share", round(float(share), 2), 0.5, "WARN" if share > 0.5 else "PASS",
        this_week.idxmax() if len(this_week) else "")
    jumps = [s for s, n in this_week.items() if s in per_week.columns and n >= 10 and n > 3 * max(per_week[s].tail(4).median(), 1)]
    add("W2 sources jumping", len(jumps), 0, "WARN" if jumps else "PASS", "; ".join(jumps))

    # W3/W4 from the daily checkpoint logs of the collection range; W5 missed daily runs.
    days = [week_start + timedelta(days=i) for i in range(1, 8)]          # daily runs Tuesday ... next Monday
    logs = []
    for day in days:
        path = cfg.data_dir / "daily" / day.isoformat() / "00I_public_access_and_date_filter_log.csv"      # no folder created
        if path.exists():
            logs.append(pd.read_csv(path, low_memory=False))
    checked = pd.concat(logs, ignore_index=True) if logs else pd.DataFrame(columns=["checkpoint_status", "source_name", "date_status"])
    if len(checked):
        blocked = checked.groupby("source_name").checkpoint_status.apply(lambda s: (s == "EXCLUDE_PUBLIC_ACCESS").mean())
        blocked_sources = sorted(blocked[blocked > 0.5].index)
        unknown_share = float((checked.date_status == "DATE_UNKNOWN").mean())
    else:
        blocked_sources, unknown_share = [], 0.0
    add("W3 sources mostly blocked", len(blocked_sources), 0, "WARN" if blocked_sources else "PASS", "; ".join(blocked_sources))
    add("W4 unknown dates share", round(unknown_share, 3), 0.10, "WARN" if unknown_share > 0.10 else "PASS")
    missed = [d.isoformat() for d in days if not (cfg.data_dir / "daily" / d.isoformat() / "DONE.json").exists()]
    add("W5 missed daily runs", len(missed), 0, "WARN" if missed else "PASS", "; ".join(missed))

    return rows, "AUTO_APPROVED"
