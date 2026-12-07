"""Check the scheduled pipeline's registries for duplicate pages and articles.

  ~/.newsintel_venv/bin/python pipeline/check_duplicates.py [--data-dir DIR]

Checks:
  1. seen_url_registry: the same URL registered twice (a page checked again on a later day).
  2. article_registry: the same canonical URL or source URL saved twice.
  3. article_registry: the same title from the same source under different URLs (likely one article at two
     addresses, e.g. with and without tracking parameters). The same story from two different sources is not
     a duplicate: it is corroboration.
  4. Daily folders: an article saved on two days.
Prints a short report and writes pipeline_data/state/duplicate_check.csv with every row found.
"""
import argparse
import re
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from newsintel.common import Config, read_table  # noqa: E402


def norm_title(title):
    title = re.sub(r"\s*[|\-–]\s*[^|\-–]{2,40}$", "", str(title))          # drop " | Site name" endings
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir")
    args = parser.parse_args()
    cfg = Config()
    if args.data_dir:
        cfg.data_dir = Path(args.data_dir).expanduser().resolve()
    state = cfg.state_dir
    seen = read_table(state / "seen_url_registry.csv")
    articles = read_table(state / "article_registry.csv")
    if len(articles):
        articles = articles[articles.status != "NOT_ARTICLE"]       # removed pages are not articles
    found = []

    dup_seen = seen[seen.duplicated("url", keep=False)] if len(seen) else seen
    for row in dup_seen.itertuples():
        found.append({"check": "1 page registered twice", "key": row.url, "run_date": row.run_date, "detail": row.checkpoint_status})

    for column, name in (("canonical_url", "2 same canonical URL saved twice"), ("source_url", "2 same source URL saved twice")):
        values = articles[articles[column] != ""] if len(articles) else articles
        for row in values[values.duplicated(column, keep=False)].itertuples():
            found.append({"check": name, "key": getattr(row, column), "run_date": row.run_date, "detail": row.daily_article_id})

    if len(articles):
        articles = articles.assign(title_key=articles.title.map(norm_title))
        same = articles[(articles.title_key != "") & articles.duplicated(["source_name", "title_key"], keep=False)]
        for row in same.itertuples():
            found.append({"check": "3 same title and source, different URL", "key": f"{row.source_name}: {row.title}",
                          "run_date": row.run_date, "detail": f"{row.daily_article_id} {row.source_url}"})
        days = articles.groupby("canonical_url").run_date.nunique()
        for url in days[(days > 1) & (days.index != "")].index:
            found.append({"check": "4 article saved on two days", "key": url,
                          "run_date": ", ".join(sorted(articles[articles.canonical_url == url].run_date)), "detail": ""})

    report = pd.DataFrame(found, columns=["check", "key", "run_date", "detail"])
    report.to_csv(state / "duplicate_check.csv", index=False)
    print(f"Pages checked so far: {len(seen)} | articles saved: {len(articles)} | daily runs: {articles.run_date.nunique() if len(articles) else 0}")
    if report.empty:
        print("No duplicates found.")
    else:
        print(report.groupby("check").size().to_string())
        print(report.head(20).to_string(index=False))
    print("Details:", state / "duplicate_check.csv")


if __name__ == "__main__":
    main()
