"""Levels 2 and 3: the weekly review list (Data Contract v1.4, section 8.6).

Usage: python build_review_list.py <run folder> <Step 4 output folder> [--week YYYY-MM-DD] [--out FILE.xlsx]
  --week: the reporting week (its Monday); default the latest week with events.
Writes <Step 4 folder>/checks/Review_List_<week>.xlsx (or --out):
  Summary            what was flagged, by flag
  Flagged            level 2: items a script found suspicious; a person marks each one right or wrong
  Drift              level 2: this week's counts against the median of the 3 weeks before
  Top_Events         level 3: the week's top events with their evidence, four questions to answer
  Sample_Records     level 3: 10 countable and 5 not-counted records drawn at random (same draw for the same week)
Nothing in the tables is changed; the verdict columns are left empty for the reviewer.
"""
import re
import sys
from pathlib import Path

import pandas as pd

BUY = {"PROCURE_EARLY", "NEGOTIATE"}
BIG_TIMES, BIG_PERCENT = 10, 100
DRIFT_LOW, DRIFT_HIGH, DRIFT_MIN = 0.6, 1.4, 5          # outside 0.6x-1.4x of the median, when the median is >= 5
UNMAPPED_MIN = 3
SAMPLE_COUNTABLE, SAMPLE_OTHER = 10, 5
NUMBER = re.compile(r"(?<![A-Za-z\d.,])\d[\d,]*(?:\.\d+)?")     # not the tail of a name such as B300


def numbers(text):
    return {n.replace(",", "").rstrip(".") for n in NUMBER.findall(str(text))}


def build(run, tables, week=None, out=None):
    run, tables = Path(run), Path(tables)
    src = tables / "cumulative"
    record = pd.read_csv(src / "record.csv")
    audit = pd.read_csv(src / "record_audit.csv")
    event = pd.read_csv(src / "event.csv")
    link = pd.read_csv(src / "event_record.csv")
    if "family_remapped" not in audit:
        audit["family_remapped"] = None          # tables built before rule 4.4 item 5 (2026-11-01)
    record = record.merge(audit[["record_id", "family_remapped", "not_counted_because"]], on="record_id", how="left")
    coverage_path = src / "weekly_coverage.csv"
    mode = (pd.read_csv(coverage_path).set_index("week_start").collection_mode.to_dict()
            if coverage_path.exists() else {})
    week = week or event.week_start.max()
    ev = event[event.week_start == week]
    # A record's week here is its reporting_week (2026-11-14): a late article keeps the week_start of its publication
    # date but belongs to the week of the run that took it, its event's week_start (contract 5.1, 8.4).
    week_of = "reporting_week" if "reporting_week" in record else "week_start"     # tables from before 2026-10-26
    rec = record[record[week_of] == week]
    # record_id repeats across runs (contract 8.2 item 19), so a member is the record of its event's week (2026-11-03)
    members = (link.merge(event[["event_id", "week_start"]], on="event_id")
               .merge(record[["record_id", week_of, "evidence", "magnitude_text", "raw_entity", "source_url"]
                             + [c for c in ("reference_period",) if c in record]]
                      .rename(columns={week_of: "week_start"}), on=["record_id", "week_start"]))
    evidence_of = members.groupby("event_id").evidence.apply(lambda s: "\n".join(f"- {e}" for e in s.drop_duplicates().head(4)))

    flags = []

    def flag(code, why, row, kind="event"):
        flags.append({"flag": code, "why": why, "item": row.get("event_id") if kind == "event" else row.get("record_id"),
                      "macro_category": row.get("macro_category"), "product_family": row.get("product_family"),
                      "signal_type": row.get("signal_type"), "market_effect": row.get("market_effect"),
                      "timeframe": row.get("timeframe"), "recommended_action": row.get("recommended_action"),
                      "magnitude_text": row.get("magnitude_text"), "source_count": row.get("source_count"),
                      "evidence": evidence_of.get(row.get("event_id"), "") if kind == "event" else row.get("evidence"),
                      "url": row.get("representative_url") if kind == "event" else row.get("source_url"),
                      "verdict (right / wrong)": "", "note": ""})

    # F1 a buy or negotiate action resting on one source
    for _, row in ev[ev.recommended_action.isin(BUY) & (ev.source_count == 1)].iterrows():
        flag("F1", "buy or negotiate from a single source", row)
    # F2 a very large size
    sized = rec[rec.is_countable & rec.magnitude_value.notna()]
    big = sized[((sized.magnitude_unit == "times") & (sized.magnitude_value >= BIG_TIMES))
                | ((sized.magnitude_unit == "percent") & (sized.magnitude_value.abs() >= BIG_PERCENT))]
    for _, row in big.iterrows():
        flag("F2", f"size {row.magnitude_text}: a change, or a comparison between products?", row, kind="record")
    # F3 the opposite effect to the week before, for the same family, signal and timeframe
    weeks = sorted(event.week_start.unique())
    before = weeks[weeks.index(week) - 1] if week in weeks and weeks.index(week) > 0 else None
    if before:
        prev = event[event.week_start == before].groupby(["product_family", "signal_type", "timeframe"]).market_effect.apply(set)
        for _, row in ev[ev.market_effect.isin(["Tightening", "Easing"])].iterrows():
            other = "Easing" if row.market_effect == "Tightening" else "Tightening"
            seen = prev.get((row.product_family, row.signal_type, row.timeframe), set())
            if other in seen and row.market_effect not in seen:
                flag("F3", f"{other} the week before ({before}), {row.market_effect} now", row)
    # F4 a family changed by a rule (4.4 item 5)
    for _, row in rec[rec.family_remapped.notna()].iterrows():
        flag("F4", f"family changed by rule: {row.family_remapped}", row, kind="record")
    # F5 an article whose dates disagree (section 2.4)
    articles = run / "01_web_articles_staging.csv"
    checkpoint = run / "00I_public_access_and_date_filter_log.csv"
    if articles.exists() and checkpoint.exists():
        art = pd.read_csv(articles, usecols=lambda c: c in {"article_id", "candidate_id"})
        chk = pd.read_csv(checkpoint, usecols=lambda c: c in {"candidate_id", "date_status"})
        if {"candidate_id"} <= set(art) and "date_status" in chk:
            conflict = set(art.merge(chk, on="candidate_id")[lambda d: d.date_status == "DATE_CONFLICT"].article_id)
            for _, row in rec[rec.is_countable & rec.article_id.isin(conflict)].iterrows():
                flag("F5", "the article's dates disagree (DATE_CONFLICT)", row, kind="record")
    # F6 a number in the event text that none of its records gives (quote, size, component name or period, which the
    # text prompt passes on: "limited in 2027" from reference_period 2027, 2026-11-02)
    for _, row in ev[ev.event_summary.notna()].iterrows():
        own = members[members.event_id == row.event_id]
        known = set().union(*[numbers(t) for t in pd.concat([own.evidence, own.magnitude_text, own.raw_entity, own.get("reference_period", pd.Series(dtype=str))]).dropna()],
                            numbers(row.source_count), numbers(row.article_count), set())
        extra = sorted(numbers(row.event_summary) - known)
        if extra:
            flag("F6", "number in the event text not found in its records: " + ", ".join(extra), row)
    # F7 a component named often but not in the Keyword Master (adding a term needs approval)
    unmapped = rec[rec.macro_category == "Unmapped"]
    counts = unmapped.raw_entity.str.lower().str.strip().value_counts()
    for entity, n in counts[counts >= UNMAPPED_MIN].items():
        first = unmapped[unmapped.raw_entity.str.lower().str.strip() == entity].iloc[0]
        flag("F7", f"'{entity}' unmapped {n} times this week: Keyword Master candidate?", first, kind="record")
    flagged = pd.DataFrame(flags, columns=["flag", "why", "item", "macro_category", "product_family", "signal_type",
                                           "market_effect", "timeframe", "recommended_action", "magnitude_text",
                                           "source_count", "evidence", "url", "verdict (right / wrong)", "note"])

    # Drift: this week against the median of the three weeks before. Backfill weeks were collected at uneven depth
    # (6.5), so they are shown but never flag; the comparison is meaningful once three scheduled weeks exist.
    def metrics(w):
        r, e = record[record[week_of] == w], event[event.week_start == w]
        out = {"records": len(r), "countable records": int(r.is_countable.sum()), "claims": len(e)}
        out.update({f"countable {s}": int((r.is_countable & (r.signal_type == s)).sum())
                    for s in ("Availability", "Capacity", "Price", "Lead Time", "Lifecycle")})
        out.update({f"action {a}": int((e.recommended_action == a).sum())
                    for a in ("PROCURE_EARLY", "NEGOTIATE", "MONITOR", "NO_ACTION")})
        return out
    earlier = [w for w in weeks if w < week][-3:]
    baseline_scheduled = bool(earlier) and all(mode.get(w, "scheduled") == "scheduled" for w in earlier)
    now = metrics(week)
    past = pd.DataFrame([metrics(w) for w in earlier]) if earlier else pd.DataFrame(columns=list(now))
    drift = []
    for name, value in now.items():
        median = float(past[name].median()) if len(past) else None
        ratio = value / median if median else None
        out_of_range = median is not None and median >= DRIFT_MIN and not (DRIFT_LOW <= ratio <= DRIFT_HIGH)
        drift.append({"metric": name, "this week": value, "median of weeks before": median,
                      "weeks compared": ", ".join(earlier), "ratio": round(ratio, 2) if ratio else None,
                      "flag": ("CHECK" if baseline_scheduled else "(backfill baseline, not flagged)") if out_of_range else ""})
    drift = pd.DataFrame(drift)

    # Level 3: top events, with the four questions
    top = ev[ev.is_top_event].sort_values(["macro_category", "rank_in_category"])
    top_events = pd.DataFrame({
        "macro_category": top.macro_category, "rank": top.rank_in_category, "product_family": top.product_family,
        "signal_type": top.signal_type, "market_effect": top.market_effect, "timeframe": top.timeframe,
        "magnitude_text": top.magnitude_text, "recommended_action": top.recommended_action,
        "source_count": top.source_count, "event_summary": top.event_summary,
        "evidence": top.event_id.map(evidence_of), "url": top.representative_url, "event_id": top.event_id,
        "1 the text says this (y/n)": "", "2 direction right (y/n)": "", "3 current, not past (y/n)": "",
        "4 size right (y/n/none)": "", "note": ""})

    seed = int(str(week).replace("-", ""))
    pool = rec[rec.is_countable]
    other = rec[rec.not_counted_because.isin(["Background remark", "Historical period"])]
    sample = pd.concat([pool.sample(min(SAMPLE_COUNTABLE, len(pool)), random_state=seed).assign(drawn_from="countable"),
                        other.sample(min(SAMPLE_OTHER, len(other)), random_state=seed).assign(drawn_from="not counted")])
    sample = sample[["drawn_from", "not_counted_because", "macro_category", "product_family", "raw_entity", "signal_type",
                     "raw_direction", "market_effect", "timeframe", "magnitude_text", "evidence", "source_name",
                     "source_url", "record_id"]].assign(**{"right (y/n)": "", "if wrong, what": ""})

    summary = pd.DataFrame([
        ("Reporting week", week), ("Claims this week", len(ev)), ("Top events to read (level 3)", len(top_events)),
        ("Records sampled (level 3)", len(sample)),
        *[(f"Flag {code}", int((flagged.flag == code).sum())) for code in ("F1", "F2", "F3", "F4", "F5", "F6", "F7")],
        ("Drift metrics to check", int((drift.flag == "CHECK").sum())),
    ], columns=["item", "value"])
    out = Path(out) if out else tables / "checks" / f"Review_List_{week}.xlsx"
    out.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(out, engine="openpyxl") as xl:
        for name, frame in (("Summary", summary), ("Flagged", flagged), ("Drift", drift),
                            ("Top_Events", top_events), ("Sample_Records", sample)):
            frame.to_excel(xl, sheet_name=name, index=False)
            xl.sheets[name].freeze_panes = "A2"
    return out, summary, flagged, drift


if __name__ == "__main__":
    args, opts = [], {}
    it = iter(sys.argv[1:])
    for a in it:
        if a in ("--week", "--out"):
            opts[a[2:]] = next(it)
        else:
            args.append(a)
    if len(args) != 2:
        sys.exit(__doc__)
    out, summary, flagged, drift = build(*args, week=opts.get("week"), out=opts.get("out"))
    pd.set_option("display.width", 220); pd.set_option("display.max_colwidth", 100)
    print(summary.to_string(index=False))
    print(flagged[["flag", "why", "item", "product_family", "recommended_action"]].to_string(index=False))
    print(drift.to_string(index=False))
    print("saved", out)
