"""Record the articles of a manual (notebook) run as earlier articles, and remove them from the daily runs.

  ~/.newsintel_venv/bin/python pipeline/import_prior_articles.py v7/web_pipeline_output [--data-dir DIR]

1. Adds every PASS article of the run folder (00I and 01) to state/prior_articles.csv: one row per source,
   final and canonical URL. The daily duplicate check compares each new article with these (when published
   in its 7 days) and with the articles of the 7 days before (Data Contract v1.4, section 8.5).
2. Applies the same check to the articles already saved by daily runs and still waiting for their week
   (status COLLECTED): a duplicate gets status DUPLICATE in the article registry and is listed in that
   day's duplicates_removed.csv; that day's articles.csv keeps only the different ones (the full file is
   kept as articles_before_dedup.csv).
"""
import argparse
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from newsintel.common import Config, append_table, read_table  # noqa: E402
from newsintel.daily import ARTICLE_COLUMNS, PRIOR_COLUMNS  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("run_folder")
    parser.add_argument("--data-dir")
    args = parser.parse_args()
    cfg = Config()
    if args.data_dir:
        cfg.data_dir = Path(args.data_dir).expanduser().resolve()
    run = Path(args.run_folder).expanduser().resolve()
    checked = pd.read_csv(run / "00I_public_access_and_date_filter_log.csv", dtype=str, keep_default_na=False)
    staged = pd.read_csv(run / "01_web_articles_staging.csv", dtype=str, keep_default_na=False)
    ids = staged.set_index("candidate_id").article_id

    prior_path = cfg.state_dir / "prior_articles.csv"
    prior = read_table(prior_path, PRIOR_COLUMNS)
    known = set(prior.url)
    rows = []
    for r in checked[checked.checkpoint_status == "PASS"].itertuples():
        for url in (r.canonical_url, r.final_url, r.source_url):
            if url and url not in known:
                rows.append({"url": url, "origin": f"{run.parent.name} run {r.run_id[:8]}",
                             "article_id": ids.get(r.candidate_id, r.candidate_id),
                             "publication_date": r.publication_date, "title": r.page_title})
                known.add(url)
    append_table(prior_path, rows)
    prior = read_table(prior_path, PRIOR_COLUMNS).drop_duplicates("url").set_index("url")
    print(f"prior_articles.csv: {len(rows)} URLs added from {run} ({len(prior)} in all)")

    reg_path = cfg.state_dir / "article_registry.csv"
    registry = read_table(reg_path, ARTICLE_COLUMNS)
    removed = {}
    for i, r in registry[registry.status == "COLLECTED"].iterrows():
        hit = next((u for u in (r.canonical_url, r.final_url, r.source_url) if u and u in prior.index), None)
        if hit:
            registry.loc[i, "status"] = "DUPLICATE"
            removed.setdefault(r.run_date, []).append({
                "run_date": r.run_date, "daily_run_id": r.daily_run_id, "candidate_id": r.candidate_id,
                "source_name": r.source_name, "title": r.title, "publication_date": r.publication_date,
                "source_url": r.source_url, "canonical_url": r.canonical_url, "matched_url": hit,
                "duplicate_of": prior.loc[hit, "article_id"], "duplicate_origin": prior.loc[hit, "origin"],
                "daily_article_id": r.daily_article_id})
    for run_date, dups in removed.items():
        folder = cfg.data_dir / "daily" / run_date
        append_table(folder / "duplicates_removed.csv", dups)
        store = folder / "articles.csv"
        if store.exists():
            articles = pd.read_csv(store, dtype=str, keep_default_na=False)
            backup = folder / "articles_before_dedup.csv"
            if not backup.exists():
                articles.to_csv(backup, index=False)
            drop = {d["daily_article_id"] for d in dups}
            articles[~articles.daily_article_id.isin(drop)].to_csv(store, index=False)
        print(f"{run_date}: {len(dups)} duplicates removed; {folder / 'duplicates_removed.csv'}")
    registry.to_csv(reg_path, index=False)
    print(f"article_registry.csv: {sum(len(d) for d in removed.values())} articles set to DUPLICATE")


if __name__ == "__main__":
    main()
