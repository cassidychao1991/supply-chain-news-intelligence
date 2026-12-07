"""News links cited in a past report -> the existing web pipeline (fetch, clean, chunk, LLM extraction, Step 4).

For a report whose sources are already known (the "Sources and further reading" pages of a client's quarterly
market report), website discovery is not needed: the links are read from a local file and take the place of
the discovery result. Everything after that is the notebook's own code, run by marker as the scheduled jobs
do (newsintel/nbrunner.py), and the Step 4 scripts.

  python pipeline/run_report_sources.py FILE [--name 2025-Q1]

FILE (any local path)
  .pptx   the pages titled "Sources and further/future reading" (or --slides 73-79; --slides all)
  .pdf    the pages with that title (or --pages 70-77; --pages all); needs the pypdf package
  .csv / .xlsx   a column named url (optional: title); without one, every cell that holds a link
  .txt    one link per line

Options
  --name NAME            the folder of this run under report_sources/ (default: the file name)
  --slides / --pages S   pages of the file to read, e.g. 73-79 or 65,67-69 or all
  --skip-domains D ...   links on these domains are listed but not requested
                         (default: digitimes.com sharepoint.com; give none to skip nothing)
  --until STAGE          stop after links | fetch | llm | step4 (default step4)
  --redo STAGE           do fetch | llm | step4 again, and the stages after it. Earlier outputs are kept under
                         a new name. --redo llm pays for the OpenAI calls again. --redo fetch asks only for
                         the pages not saved yet; delete the pages/ folder to request every page again.
  --window START END     the report's period: the reporting weeks Step 4 builds (default: the longest run of
                         publication dates with no gap over 31 days). A page dated after it is not processed.
  --out-root DIR         where the run folders go (default: <project>/report_sources)
  --config FILE          another config.toml (default: pipeline/config.toml)

Stages and what they write, in report_sources/<name>/
  links   00_source_links.csv                 every link of the file: where it was found, its text, what happens to it
  fetch   pages/                              one saved page per link (a rerun does not request it again)
          web_pipeline_output/00I, 01, 02     access check per link, article text, chunks; run_manifest_discovery.json
          links_not_processed.csv             every link that did not become an article, and why
  llm     web_pipeline_output/03B, 03C, 03D   notebook Cells 11B to 19 (OpenAI API, paid)
  step4   contract_tables/                    build_tables.py, write_event_text.py, check_values.py
          Step4_Review_<name>_all_weeks.xlsx  one workbook for all weeks (not the weekly Power BI files)

Rules that differ from a scheduled run (owner's decisions, 2026-11-10)
  - No website discovery; the links are the candidates. Hosts of the links are the allowlist of this run.
  - Access check kept (robots.txt, paywall, login, blocked, no article text): notebook Cell 2B, unchanged.
  - No scope screen: the report's author chose the articles. The scope the screen would give is recorded in
    00I (scope_relevance) and the status of the normal rules in checkpoint_status_normal_rules, for information.
  - The report's period (see --window) is not a filter on what the author chose, with one exception: a page
    dated after the period has changed since it was cited (data pages, live blogs, market-report pages that are
    updated), so today's text is not the cited source; it is listed as DATED_AFTER_PERIOD and not processed.
    A page dated before the period is processed; Step 4's rule for late articles then applies to it.
  - Publication date: the notebook's rule (article metadata, then the URL path). Sources that disagree: the
    first one is used and the row keeps date_status = DATE_CONFLICT. No date at all: the link is not
    processed (REVIEW_DATE_UNKNOWN in links_not_processed.csv); a date is never guessed.
  - Step 4 treats the run as a backfill (weekly_coverage.collection_mode), one reporting week at a time.
  - No email alerts. Nothing under pipeline_data/ is read or written, and the scheduled jobs are not touched.

The list of LLM cells below repeats newsintel/phase2.py (run_llm); a cell added there must be added here too.
A cell that was renamed or removed makes the run fail with a clear message.
"""
import argparse
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import traceback
import uuid
import zipfile
from datetime import date, timedelta
from pathlib import Path
from xml.etree import ElementTree as ET

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from newsintel.common import PROJECT_DIR, Config, file_hash, local_now, log_to, now_utc  # noqa: E402
from newsintel.nbrunner import NotebookRunner  # noqa: E402
from newsintel.phase2 import STEP4, VALIDATION, _api_key, _error_text, _script, _set_aside  # noqa: E402

STAGES = ["links", "fetch", "llm", "step4"]
DEFAULT_SKIP_DOMAINS = ["digitimes.com", "sharepoint.com"]
PERIOD_MAX_GAP_DAYS = 31
SOURCES_TITLE = re.compile(r"sources?\s+and\s+(?:further|future)\s+reading", re.I)
URL = re.compile(r"https?://[^\s\"'<>|]+", re.I)
LINK_COLUMNS = ["link_id", "found_in", "link_text", "url", "normalized_url", "host", "status", "status_detail"]
LLM_OUTPUTS = ("03B_web_intelligence_raw_openai.csv", "03B_openai_processing_log.csv", "03C_token_usage_log.csv",
               "03D_token_summary.csv")
# The cells of newsintel/phase2.py run_llm, in its order (see the note at the end of the module text).
LLM_CELLS = ("Securely load the OpenAI API key", "class IntelligenceRecord(BaseModel)", 'SYSTEM_PROMPT = """',
             "def build_batch_prompt", "CELL 16 - OPENAI MULTI-CHUNK TEST", "CELL 17A - PRE-RUN TOKEN ESTIMATE",
             "CELL 17 - OPENAI BATCH INTELLIGENCE EXTRACTION",
             'file3_path = OUTPUT_DIR / "03B_web_intelligence_raw_openai.csv"')
LLM_QA_CELLS = ("CELL 18 - FILE 3B QUALITY ASSURANCE", "CELL 18B - OBSERVED LLM COST BENCHMARK",
                "CELL 18C - TOKEN CONSUMPTION")


# ---------------------------------------------------------------- links from a local file
def page_numbers(text):
    """'73-79,81' -> {73, ..., 79, 81}; None or 'all' -> None."""
    if not text or text.strip().lower() == "all":
        return None
    wanted = set()
    for part in text.split(","):
        first, _, last = part.strip().partition("-")
        wanted.update(range(int(first), int(last or first) + 1))
    return wanted


def links_from_pptx(path, pages):
    """(found_in, link text, url) of every link on the chosen slides, in slide order as PowerPoint shows it."""
    a = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
    r = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
    p = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
    rel = "{http://schemas.openxmlformats.org/package/2006/relationships}"
    with zipfile.ZipFile(path) as z:
        def targets(rels_name):
            if rels_name not in z.namelist():
                return {}
            return {x.get("Id"): (x.get("Target"), x.get("TargetMode")) for x in ET.fromstring(z.read(rels_name)).iter(f"{rel}Relationship")}

        deck = targets("ppt/_rels/presentation.xml.rels")
        order = [deck[s.get(f"{r}id")][0] for s in ET.fromstring(z.read("ppt/presentation.xml")).iter(f"{p}sldId")]
        slides = []
        for number, target in enumerate(order, start=1):
            name = "ppt/" + target.lstrip("/").removeprefix("ppt/")
            root = ET.fromstring(z.read(name))
            folder, _, file = name.rpartition("/")
            external = {rid: t for rid, (t, mode) in targets(f"{folder}/_rels/{file}.rels").items()
                        if mode == "External" and URL.match(t or "")}
            text = " ".join(t.text or "" for t in root.iter(f"{a}t"))
            found, seen = [], set()
            for paragraph in root.iter(f"{a}p"):          # a link's text may be split over several runs
                by_url = {}
                for run in paragraph:
                    click = run.find(f"{a}rPr/{a}hlinkClick")
                    url = external.get(click.get(f"{r}id")) if click is not None else None
                    if url:
                        by_url.setdefault(url, []).append("".join(t.text or "" for t in run.iter(f"{a}t")))
                for url, parts in by_url.items():
                    found.append((f"slide {number}", " ".join("".join(parts).split()), url))
                    seen.add(url)
            for click in root.iter(f"{a}hlinkClick"):     # links on pictures and shapes carry no text
                url = external.get(click.get(f"{r}id"))
                if url and url not in seen:
                    found.append((f"slide {number}", "", url))
                    seen.add(url)
            slides.append((number, bool(SOURCES_TITLE.search(text)), found))
    return _chosen(slides, pages, "slide")


def links_from_pdf(path, pages):
    try:
        from pypdf import PdfReader
    except ImportError:
        sys.exit(f"Reading a PDF needs the pypdf package: {sys.executable} -m pip install pypdf")
    sheets = []
    for number, page in enumerate(PdfReader(str(path)).pages, start=1):
        found = []
        for annotation in page.get("/Annots") or []:
            item = annotation.get_object()
            action = item.get("/A")
            action = action.get_object() if action is not None else {}
            if item.get("/Subtype") == "/Link" and URL.match(str(action.get("/URI", ""))):
                found.append((f"page {number}", "", str(action["/URI"])))
        sheets.append((number, bool(SOURCES_TITLE.search(page.extract_text() or "")), found))
    return _chosen(sheets, pages, "page")


def _chosen(sheets, pages, unit):
    """The links of the chosen pages: the ones asked for, else the pages titled as source pages, else all."""
    if pages is not None:
        missing = sorted(pages - {n for n, _, _ in sheets})
        if missing:
            sys.exit(f"The file has no {unit} {missing} (it has {len(sheets)}).")
        use, how = pages, f"{unit}s asked for"
    else:
        use = {n for n, titled, found in sheets if titled and found}
        how = f"{unit}s titled 'Sources and further reading'"
        if not use:
            use, how = {n for n, _, found in sheets if found}, f"no {unit} has that title: every {unit} with links"
    print(f"Reading {how}: {_ranges(use)}")
    return [link for n, _, found in sheets if n in use for link in found]


def _ranges(numbers):
    numbers, parts = sorted(numbers), []
    for n in numbers:
        if parts and parts[-1][1] == n - 1:
            parts[-1][1] = n
        else:
            parts.append([n, n])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in parts) or "none"


def links_from_table(path):
    frame = (pd.read_excel(path, dtype=str, sheet_name=None) if path.suffix.lower() in (".xlsx", ".xlsm")
             else {"": pd.read_csv(path, dtype=str, encoding="utf-8-sig")})
    found = []
    for sheet, table in frame.items():
        names = {str(c).strip().lower(): c for c in table.columns}
        url_column = next((names[n] for n in ("url", "source_url", "link") if n in names), None)
        title_column = next((names[n] for n in ("title", "link_text", "article_title") if n in names), None)
        for index, row in table.iterrows():
            where = f"{sheet + ' ' if sheet else ''}row {index + 2}"
            cells = [row[url_column]] if url_column is not None else list(row)
            title = str(row[title_column]).strip() if title_column is not None and pd.notna(row[title_column]) else ""
            for cell in cells:
                for url in URL.findall(str(cell)) if pd.notna(cell) else []:
                    found.append((where, title, url))
    return found


def links_from_text(path):
    return [(f"line {n}", "", url) for n, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), start=1)
            for url in URL.findall(line)]


def read_links(path, pages):
    kind = path.suffix.lower()
    if kind == ".pptx":
        return links_from_pptx(path, pages)
    if kind == ".pdf":
        return links_from_pdf(path, pages)
    if kind in (".csv", ".xlsx", ".xlsm"):
        return links_from_table(path)
    if kind in (".txt", ".md"):
        return links_from_text(path)
    sys.exit(f"File type {kind or '(none)'} is not read. Use .pptx, .pdf, .csv, .xlsx or .txt.")


# ---------------------------------------------------------------- notebook
def open_notebook(cfg, run_dir):
    """Cells 2, 2A, 2B and 2H-1: settings, Source Master, crawler, URL helpers. No request is sent."""
    nb = NotebookRunner(cfg.notebook)
    nb.run("MODEL_NAME = ", regex={
        r'^OUTPUT_DIR = Path\(.*\)$': f"OUTPUT_DIR = Path({str(run_dir)!r})",
        r'^SOURCE_MASTER_PATH = Path\(.*$': f"SOURCE_MASTER_PATH = Path({str(cfg.source_master)!r})",
        r'^KEYWORD_MASTER_PATH = Path\(.*$': f"KEYWORD_MASTER_PATH = Path({str(cfg.keyword_master)!r})",
    })
    nb.run("CELL 2A - LOAD APPROVED WEBSITE SEEDS")
    nb.run("CELL 2B - POLITE CRAWLER")
    # No publication window in this run: every date is "in range" for the notebook's date check.
    nb.run("NEW CELL 2H-1", regex={
        r'^FIXED_WINDOW_START = .*$': 'FIXED_WINDOW_START = "2000-01-01"',
        r'^FIXED_WINDOW_END = .*$': f'FIXED_WINDOW_END = "{(local_now(cfg).date() + timedelta(days=1)).isoformat()}"',
    })
    return nb


def link_table(nb, links, skip_domains):
    """One row per link of the file; the first of several links to the same page is the one that is used."""
    ns, rows, first = nb.ns, [], {}
    for found_in, text, url in links:
        normalized = ns["_normalize_discovery_url"](url)
        host = ns["_host"](normalized) if normalized else ""
        row = {"link_id": "", "found_in": found_in, "link_text": text, "url": url, "normalized_url": normalized or "",
               "host": host, "status": "TO_FETCH", "status_detail": ""}
        if not normalized:
            row.update(status="NOT_A_WEB_LINK")
        elif normalized in first:
            row.update(link_id=first[normalized]["link_id"], status="SAME_LINK_AGAIN", status_detail=first[normalized]["found_in"])
            if text and not first[normalized]["link_text"]:
                first[normalized]["link_text"] = text
        else:
            row["link_id"] = "RS" + hashlib.sha1(normalized.encode()).hexdigest()[:10]
            skipped = next((d for d in skip_domains if host == d or host.endswith("." + d)), None)
            if skipped:
                row.update(status="SKIPPED_DOMAIN", status_detail=skipped)
            first[normalized] = row
        rows.append(row)
    return pd.DataFrame(rows, columns=LINK_COLUMNS)


def source_of(ns):
    """host -> (source_id, source_name, seed_url). Pilot sources keep their Source Master id and name; another
    Source Master row gives its name; a site that is not in the Source Master is named by its domain."""
    root, registry = ns["root_domain"], ns["df_source_registry"]
    pilot = {root(r.host): (r.source_id, r.source_name, r.normalized_url) for r in registry[::-1].itertuples()}
    names = {}
    for row in ns["df_source_master"][::-1].itertuples():
        for domain in ns["DOMAIN_PATTERN"].findall(str(getattr(row, "Domain", "") or "")):
            names[root(domain.lower().strip("."))] = str(row.Source).strip()

    def find(host):
        key = root(host)
        if key in pilot and key not in ns["SHARED_HOSTING_ROOTS"]:
            return pilot[key]
        return f"EXT_{key}", names.get(key, key), f"https://{host}/"
    return find


class SavedPage:
    """A page saved by an earlier run, in the three attributes notebook Cell 5 reads from a response."""
    def __init__(self, status_code, content_type, text):
        self.status_code, self.text, self.headers = status_code, text, {"Content-Type": content_type}


# ---------------------------------------------------------------- stage: fetch
def run_fetch(cfg, nb, links, out, run_dir, name, source_file, skip_domains, window):
    ns = nb.ns
    started = now_utc()
    todo = links[links.status == "TO_FETCH"].reset_index(drop=True)
    if todo.empty:
        raise RuntimeError("No link to fetch: every link is skipped or not a web link (see 00_source_links.csv).")
    # The hosts of the report's links are this run's allowlist (redirects elsewhere are not followed).
    ns["ALLOWED_HOSTS"] = set(todo.host)
    ns["ALLOWED_ROOT_DOMAINS"] = {ns["root_domain"](h) for h in ns["ALLOWED_HOSTS"]}
    nb.run("NEW CELL 2H-3B")                                   # scope vocabulary: recorded, not applied
    source = nb.cell("NEW CELL 2H-4 - CHECK CANDIDATE ACCESS")
    definitions, cut, _ = source.partition("\ncandidate_check_records = []")
    if not cut:
        raise LookupError("Notebook Cell 2H-4: the line 'candidate_check_records = []' that ends its definitions was not found.")
    exec(compile(definitions, "<notebook cell 2H-4 (definitions)>", "exec"), ns)

    run_id = str(uuid.uuid4())
    ns["DISCOVERY_RUN_ID"] = run_id
    pages = out / "pages"
    pages.mkdir(exist_ok=True)
    find_source = source_of(ns)
    rows, asked = [], 0
    for position, link in enumerate(todo.itertuples(), start=1):
        saved = pages / f"{link.link_id}.json.gz"
        record = json.loads(gzip.decompress(saved.read_bytes())) if saved.exists() else None
        if record is None or record["row"].get("access_status") in ("NETWORK_ERROR", "OFF_ALLOWLIST_REDIRECT"):
            source_id, source_name, seed_url = find_source(link.host)
            candidate = {
                "candidate_url": link.normalized_url, "candidate_id": link.link_id, "source_id": source_id,
                "source_name": source_name, "seed_url": seed_url, "discovery_methods": "report_link",
                "candidate_title": link.link_text or None, "publication_date_hint": None, "date_hint_source": None}
            row = ns["_check_candidate"](candidate)
            # The cited address now forwards to another site (the publisher moved): that site is allowed for
            # this run and the link is checked once more. robots.txt and the access check apply as before.
            moved_to = str(row.get("access_evidence") or "").partition("Redirect target: ")[2]
            if row["access_status"] == "OFF_ALLOWLIST_REDIRECT" and ns["_host"](moved_to):
                ns["ALLOWED_HOSTS"].add(ns["_host"](moved_to))
                ns["ALLOWED_ROOT_DOMAINS"].add(ns["root_domain"](ns["_host"](moved_to)))
                row = ns["_check_candidate"](candidate)
            response = ns["CRAWL_CACHE"].get(link.normalized_url)
            page = None if response is None else {"status_code": response.status_code, "text": response.text,
                                                  "content_type": response.headers.get("Content-Type")}
            record = {"row": row, "page": page}
            saved.write_bytes(gzip.compress(json.dumps(record, default=str).encode()))
            asked += 1
        row = dict(record["row"], run_id=run_id)
        if record["page"]:
            ns["CRAWL_CACHE"][link.normalized_url] = SavedPage(**record["page"])
        rows.append(row)
        print(f"[{position}/{len(todo)}] {row['access_status']:<22} {row.get('publication_date') or row['date_status']:<13} {link.normalized_url[:110]}")

    registry = pd.DataFrame(rows, columns=ns["REGISTRY_COLUMNS"])
    registry["checkpoint_status_normal_rules"] = registry.checkpoint_status
    # Sources that disagree on the date: the first one in the notebook's order of priority is used.
    conflict = registry.date_status.eq("DATE_CONFLICT") & registry.date_candidates.fillna("").str.contains("=")
    first = registry.loc[conflict, "date_candidates"].str.split(";").str[0].str.split("=")
    registry.loc[conflict, "publication_date"] = first.str[1].str.strip()
    registry.loc[conflict, "date_source"] = first.str[0].str.strip()
    # A date before 2000 is an empty timestamp on the page (1969-12-31), not a publication date.
    dated = registry.publication_date.map(lambda v: isinstance(v, str) and v.strip()[:4] >= "2000")
    registry["checkpoint_status"] = [
        "EXCLUDE_PUBLIC_ACCESS" if access != "ACCESSIBLE" else "PASS" if has_date else "REVIEW_DATE_UNKNOWN"
        for access, has_date in zip(registry.access_status, dated)]
    # The report's period. A page dated after it has changed since the report cited it (a data page, a live
    # blog, a market-report page that is updated): what it says today is not the cited source, so it is not
    # processed. A page dated before the period is kept; Step 4's rule for late articles applies to it.
    days = sorted(date.fromisoformat(d[:10]) for d in registry.publication_date[registry.checkpoint_status == "PASS"])
    if not days:
        registry.to_csv(run_dir / "00I_public_access_and_date_filter_log.csv", index=False)
        raise RuntimeError(f"No link passed the access and date checks: {_counts(registry.checkpoint_status)}; see 00I.")
    start, end = window or main_period(days)
    later = registry.checkpoint_status.eq("PASS") & (registry.publication_date.str[:10] > end.isoformat())
    registry.loc[later, "checkpoint_status"] = "EXCLUDE_OUT_OF_RANGE"
    print(f"\nPeriod: {start} to {end} ({'--window' if window else 'longest run of dates with no gap over ' + str(PERIOD_MAX_GAP_DAYS) + ' days'})"
          f" | dated after it: {int(later.sum())} | dated before it: {sum(d < start for d in days)}")
    passed = registry[registry.checkpoint_status == "PASS"]      # two links to one article (section 2.2)
    first_ids = passed.groupby("canonical_url").candidate_id.transform("first")
    again = passed.index[passed.candidate_id.ne(first_ids)]
    registry.loc[again, "duplicate_of"] = first_ids.loc[again]
    registry.loc[again, "checkpoint_status"] = "EXCLUDE_DUPLICATE"
    registry.to_csv(run_dir / "00I_public_access_and_date_filter_log.csv", index=False)
    ns["df_candidate_article_registry"] = registry
    counts = _counts(registry.checkpoint_status)
    print("\nLinks checked:", len(registry), "| requested in this run:", asked, "|", counts)

    manifest = {"run_id": run_id}
    ns["run_manifest"] = manifest                # Cell 10 records the articles held as too long in it
    for marker in ("checkpoint_pass = df_candidate_article_registry", "def extract_date_from_url",
                   "def fetch_web_article", "acquisition_failures = []", "def clean_article_text",
                   "result = clean_article_text(article", "def chunk_article_text", "all_chunk_records = []"):
        nb.run(marker)
    articles, chunks = ns["df_web_articles"], ns["df_web_chunks_all"]
    before = int(sum(date.fromisoformat(str(d)[:10]) < start for d in articles.publication_date))
    weeks = ((end - timedelta(days=end.weekday())) - (start - timedelta(days=start.weekday()))).days // 7 + 1
    manifest.update({
        "run_id": run_id, "created_at_utc": started.isoformat(), "contract_version": "Data Contract v1.4",
        "notebook_version": ns.get("NOTEBOOK_VERSION"),
        "collection": "report_sources: links cited in a past report; no website discovery",
        "report_name": name, "links_file": str(source_file), "links_file_hash": file_hash(source_file),
        "skip_domains": skip_domains,
        "source_master_path": str(cfg.source_master), "source_master_hash": file_hash(cfg.source_master),
        "keyword_master_path": str(cfg.keyword_master), "keyword_master_hash": file_hash(cfg.keyword_master),
        "publication_start_date": start.isoformat(), "publication_end_date": end.isoformat(),
        "publication_window_from": "--window" if window else f"longest run of publication dates with no gap over {PERIOD_MAX_GAP_DAYS} days",
        "articles_dated_before_window": before, "links_dated_after_window": int(later.sum()),
        "reporting_timezone": ns["REPORTING_TIMEZONE"], "access_policy": "public_only",
        "filters": "access check applied; scope screen not applied (scope recorded only); pages dated after the "
                   "period not processed (changed since the report cited them); pages dated before it kept",
        "links_in_file": int(len(links)), "link_status_counts": _counts(links.status),
        "checkpoint_status_counts": counts, "articles": int(len(articles)), "chunks": int(len(chunks)),
        "acquisition_failures": ns["acquisition_failures"],
        "schema_versions": {"03B_web_intelligence_raw_openai.csv": ns.get("SCHEMA_VERSION_03B")},
        "llm_calls_in_discovery_stage": 0,
        "checkpoint_reviewer": "report_sources run: every cited link that is publicly readable and dated (owner, 2026-11-10)",
        "checkpoint_decision": "APPROVED", "checkpoint_decided_at": now_utc().isoformat(),
    })
    (run_dir / "run_manifest_discovery.json").write_text(json.dumps(manifest, indent=2, default=str, ensure_ascii=False))

    # Every link that did not become an article, and why.
    failed_urls = {f["source_url"] for f in ns["acquisition_failures"]}
    by_id = registry.set_index("candidate_id")
    held = {h["article_id"] for h in manifest.get("articles_held_too_long", [])}
    held_urls = set(articles.source_url[articles.article_id.isin(held)])
    not_processed = []
    for link in links.itertuples():
        reason = detail = None
        if link.status != "TO_FETCH":
            reason, detail = link.status, link.status_detail
        else:
            check = by_id.loc[link.link_id]
            if check.checkpoint_status == "EXCLUDE_PUBLIC_ACCESS":
                reason, detail = check.access_status, check.access_reason
            elif check.checkpoint_status == "EXCLUDE_OUT_OF_RANGE":
                reason = "DATED_AFTER_PERIOD"
                detail = f"page dated {check.publication_date}, period ends {end}: the page changed after the report cited it"
            elif check.checkpoint_status != "PASS":
                reason = check.checkpoint_status
                detail = check.duplicate_of if check.checkpoint_status == "EXCLUDE_DUPLICATE" else check.date_candidates
            elif link.normalized_url in failed_urls:
                reason, detail = "ACQUISITION_FAILED", "Cell 5 could not read the page"
            elif link.normalized_url in held_urls:
                reason, detail = "HELD_TOO_LONG", f"more than {ns['MAX_CHUNKS_PER_ARTICLE']} chunks; not sent to the LLM"
        if reason:
            not_processed.append({"found_in": link.found_in, "link_text": link.link_text, "url": link.url,
                                  "host": link.host, "reason": reason, "detail": detail})
    pd.DataFrame(not_processed, columns=["found_in", "link_text", "url", "host", "reason", "detail"]).to_csv(
        out / "links_not_processed.csv", index=False)
    if weeks > 26:
        print(f"WARNING: the period spans {weeks} reporting weeks ({start} to {end}). "
              "Check the dates in 01_web_articles_staging.csv, or set --window START END and --redo fetch.")
    return {"run_id": run_id, "links_checked": int(len(registry)), "pages_requested": asked, "status_counts": counts,
            "date_conflicts_first_source_used": int(conflict.sum()), "articles": int(len(articles)),
            "chunks": int(len(chunks)), "held_too_long": len(held), "publication_start_date": start.isoformat(),
            "publication_end_date": end.isoformat(), "reporting_weeks": weeks, "articles_dated_before_period": before,
            "links_dated_after_period": int(later.sum()),
            "links_hash": links_hash(links)}


def main_period(days):
    """The report's period when --window is not given: the longest run of publication dates (most articles) in
    which no two neighbouring dates are more than PERIOD_MAX_GAP_DAYS apart. A report cites a few older
    reference pages and a few pages that were updated later; both fall outside the run."""
    runs = [[days[0]]]
    for day in days[1:]:
        if (day - runs[-1][-1]).days > PERIOD_MAX_GAP_DAYS:
            runs.append([])
        runs[-1].append(day)
    best = max(runs, key=len)
    return best[0], best[-1]


def _counts(column):
    return {str(k): int(v) for k, v in column.value_counts().items()}


def links_hash(links):
    return hashlib.sha256("\n".join(sorted(links.normalized_url[links.status == "TO_FETCH"])).encode()).hexdigest()[:16]


# ---------------------------------------------------------------- stage: llm
def run_llm(cfg, nb, run_dir):
    """Notebook Cells 11B to 19 on the run folder, as newsintel/phase2.py runs them on a weekly package."""
    started = now_utc()
    os.environ["OPENAI_API_KEY"] = _api_key(cfg)          # this process only; never printed or written
    try:
        ns = nb.run("CELL 11B - LOAD A WEEKLY PACKAGE", regex={r'^PACKAGE_DIR = None\b': f"PACKAGE_DIR = Path({str(run_dir)!r})"})
        if ns.get("CHECKPOINT_DECISION") != "APPROVED":
            raise RuntimeError("Cell 11B did not find an approved decision in run_manifest_discovery.json.")
        for marker in LLM_CELLS:
            print(f"\n----- notebook: {marker}")
            nb.run(marker)
        # Saved at once, so a paid result survives an error in the QA cells (18C writes the file again).
        pd.DataFrame(ns["LLM_USAGE_LOG"]).to_csv(run_dir / "03C_token_usage_log.csv", index=False)
        for marker in LLM_QA_CELLS:
            print(f"\n----- notebook: {marker}")
            nb.run(marker)
    finally:
        os.environ.pop("OPENAI_API_KEY", None)
    log = pd.read_csv(run_dir / "03B_openai_processing_log.csv")
    tokens = pd.read_csv(run_dir / "03D_token_summary.csv").set_index("stage")
    total = tokens.loc["TOTAL"] if "TOTAL" in tokens.index else tokens.iloc[-1]
    return {"model": ns["MODEL_NAME"], "chunks_sent": int((log.llm_status != "SKIPPED_TOO_LONG").sum()),
            "chunks_failed": int((log.llm_status == "FAILED").sum()),
            "chunks_missing_from_response": int((log.llm_status == "MISSING_FROM_RESPONSE").sum()),
            "records": int(len(pd.read_csv(run_dir / "03B_web_intelligence_raw_openai.csv"))),
            "requests": int(total["requests"]), "input_tokens": int(total["input_tokens"]),
            "output_tokens": int(total["output_tokens"]), "total_tokens": int(total["total_tokens"]),
            "minutes": round((now_utc() - started).total_seconds() / 60, 1)}


# ---------------------------------------------------------------- stage: step4
def run_step4(cfg, out, run_dir, name):
    tables = out / "contract_tables"
    workbook = out / f"Step4_Review_{name}_all_weeks.xlsx"
    _set_aside(tables)
    _set_aside(workbook)
    _script([STEP4 / "build_tables.py", PROJECT_DIR, run_dir, tables, cfg.keyword_master.name])
    _script([STEP4 / "write_event_text.py", tables], env={**os.environ, "OPENAI_API_KEY": _api_key(cfg)})
    # 1 = a check failed (recorded in checks/auto_checks.csv); the rule regression test is not part of a run.
    _script([VALIDATION / "check_values.py", run_dir, tables, "--no-regression"], ok_codes=(0, 1))
    _script([STEP4 / "build_review_workbook.py", tables, workbook])
    build = json.loads((tables / "build_summary.json").read_text())
    checks = pd.read_csv(tables / "checks" / "auto_checks.csv")
    return {"workbook": workbook.name, "reporting_weeks": build.get("reporting_weeks"), "records": build.get("records"),
            "countable": build.get("countable"), "events": build.get("events"), "actions": build.get("actions"),
            "late": build.get("late"), "level1_fail": checks[checks.result == "FAIL"].check.tolist(),
            "level1_warn": checks[checks.result == "WARN"].check.tolist()}


# ---------------------------------------------------------------- entry point
def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("file")
    parser.add_argument("--name")
    parser.add_argument("--slides", "--pages", dest="pages")
    parser.add_argument("--skip-domains", nargs="*", default=DEFAULT_SKIP_DOMAINS)
    parser.add_argument("--until", choices=STAGES, default="step4")
    parser.add_argument("--redo", choices=STAGES[1:])
    parser.add_argument("--window", nargs=2, metavar=("START", "END"))
    parser.add_argument("--out-root")
    parser.add_argument("--config")
    args = parser.parse_args()

    source_file = Path(args.file).expanduser().resolve()
    if not source_file.is_file():
        sys.exit(f"File not found: {source_file}")
    cfg = Config(args.config)
    name = re.sub(r"[^\w.-]+", "_", args.name or source_file.stem).strip("_")
    out = (Path(args.out_root).expanduser().resolve() if args.out_root else PROJECT_DIR / "report_sources") / name
    run_dir = out / "web_pipeline_output"
    (out / "logs").mkdir(parents=True, exist_ok=True)
    window = tuple(date.fromisoformat(d) for d in args.window) if args.window else None
    skip_domains = [d.lower().removeprefix("www.") for d in args.skip_domains]
    last = STAGES.index(args.until)
    redo = STAGES.index(args.redo) if args.redo else len(STAGES)
    summary_file = out / "SUMMARY.json"
    summary = json.loads(summary_file.read_text()) if summary_file.exists() else {}
    summary.update({"name": name, "links_file": str(source_file)})

    def save(stage, result):
        summary[stage] = {**result, "finished_utc": now_utc().isoformat()}
        summary_file.write_text(json.dumps(summary, indent=2, default=str, ensure_ascii=False))

    if shutil.which("caffeinate"):       # macOS: no idle sleep while this run lasts (ends with the process)
        subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with log_to(out / "logs" / f"run_{local_now(cfg):%Y-%m-%d}.log"):
        try:
            print(f"Report sources run '{name}': {source_file}\nOutput folder: {out}")
            nb = open_notebook(cfg, run_dir)
            links = link_table(nb, read_links(source_file, page_numbers(args.pages)), skip_domains)
            links.to_csv(out / "00_source_links.csv", index=False)
            status = _counts(links.status)
            print(f"Links in the file: {len(links)} | {status}")
            print("Hosts to fetch:", links.host[links.status == "TO_FETCH"].value_counts().head(12).to_dict())
            save("links", {"links_in_file": int(len(links)), "status_counts": status})
            if last == 0:
                return 0

            fetch_done = "fetch" in summary and (run_dir / "02_web_chunks.csv").exists()
            if fetch_done and redo > 1 and summary["fetch"].get("links_hash") != links_hash(links):
                raise RuntimeError("The links to fetch differ from the ones this run folder was built from (another "
                                   "file, other pages or other --skip-domains). Use another --name, or --redo fetch "
                                   "(the LLM extraction and Step 4 are then done again).")
            if fetch_done and redo > 1:
                print("\nfetch: already done", {k: summary["fetch"][k] for k in ("articles", "chunks")})
            else:
                print("\n===== fetch")
                redo = min(redo, 1)                       # the later stages no longer match: they are done again
                save("fetch", run_fetch(cfg, nb, links, out, run_dir, name, source_file, skip_domains, window))
            if last == 1:
                return 0

            llm_done = (run_dir / LLM_OUTPUTS[0]).exists()
            if llm_done and redo > 2:
                print("\nllm: already done (03B exists; --redo llm sends the chunks to OpenAI again)")
            else:
                print("\n===== llm")
                redo = min(redo, 2)
                for output in LLM_OUTPUTS:
                    _set_aside(run_dir / output)
                save("llm", run_llm(cfg, nb, run_dir))
            if last == 2:
                return 0

            if "step4" in summary and (out / "contract_tables" / "build_summary.json").exists() and redo > 3:
                print("\nstep4: already done", summary["step4"].get("workbook"))
            else:
                print("\n===== step4")
                save("step4", run_step4(cfg, out, run_dir, name))
            print("\n" + json.dumps(summary, indent=2, default=str, ensure_ascii=False))
        except Exception as exc:
            traceback.print_exc()
            print(f"FAILED: {_error_text(exc)}")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
