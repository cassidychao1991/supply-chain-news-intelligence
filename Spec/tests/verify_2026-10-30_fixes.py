"""Check that the problems seen on the 03B-v5 re-extraction of run 9c18b52b (2026-10-30) are fixed.

  ~/.newsintel_venv/bin/python Spec/tests/verify_2026-10-30_fixes.py offline
      No API call and no earlier run's files (since 2026-11-09; before, run v7's saved files). Runs the notebook's and
      Step 4's own code on cases written in this file:
        D1  title-period date check: a title naming a period that ended more than 92 days before the page's date is
            held (DATE_CONFLICT), as the Q2 lead-time report dated 2026-10-15; 22 titles held or kept as expected
        D2  repeated-line cleaning: a page carrying its text twice loses the repeats; a normal page is unchanged
        M1  magnitude sign in Step 4: a change is signed ("+5%"), a level is not ("52 weeks")
        L1  no Lead Time relabel (rule 4.2 removed 2026-10-31): an Availability or Capacity record keeps its type
        F1  memory fabs (rule 4.4, 2026-11-01): the current build_tables.py on a made-up run of six records: Micron's
            and SK hynix's fabs (and a Micron fab named by its wafers) are Memory chips; TSMC's, Samsung's and an
            unnamed supplier's fabs stay Foundry services
        AC  action rules (section 5.3, 2026-11-10): the current build_tables.py on a made-up week: buy early for
            supply tightening now or for a price rising now where the subcategory also shows supply tightening;
            negotiate for an expected rise or a rise without it; no action from a stated size alone
      Run it after changing a rule in the notebook or in Spec/step4 (the weekly scheduled run does not run it).

  ~/.newsintel_venv/bin/python Spec/tests/verify_2026-10-30_fixes.py prompt <03E_prompt_test_comparison.csv>
      After Cell 16B has run in Colab on its 03B-v6 verification chunks (19 chunks of run 9c18b52b):
        R*  signal_role: a market report's own judgments reported; asides, promotion and advice background;
            the Fadu testimony historical
        P*  rule 29: no Price record for a consumer product's selling price; the RAM +500% trend kept
        K*  magnitude_kind: lead times and capacities are levels, price rises and "four to nine fabs" are changes
        C*  Capacity (producers' side) versus Availability (buyers' side), rule 32 (2026-10-31)
        T*  03B-v7 (2026-11-01): multiples recorded in the unit times; technical specifications not Capacity (rule 33)
        Q*  03B-v7 (2026-11-01): both ends of a range kept; lead times in months converted to weeks
        D*  03B-v7 (2026-11-01): a change from A to B gives the change and B (magnitude_to), never A (rule 34)

Prints one line per check (PASS / FAIL / MISSING) and a total. Data Contract v1.4, sections 2.4, 3.3 and 3.5.
"""
import json
import re
import sys
from datetime import date
from pathlib import Path

import pandas as pd

PROJECT = Path(__file__).resolve().parents[2]
NOTEBOOK = PROJECT / "Web_Extraction_OpenAI_Luna_Batched_Complete_with_Crawling_v1_Website_Discovery.ipynb"
results = []


def check(code, name, ok, detail=""):
    status = "MISSING" if ok is None else "PASS" if ok else "FAIL"
    results.append((code, status, name, detail))


def notebook_cell(marker):
    cells = json.loads(NOTEBOOK.read_text(encoding="utf-8"))["cells"]
    return next("".join(c["source"]) for c in cells if c["cell_type"] == "code" and marker in "".join(c["source"]))


# ----------------------------------------------------------------------------- offline
# Since 2026-11-09 the offline checks use no earlier run's files (no v7/): D1 and D2 run the notebook's functions on
# cases written here, F1 runs the current Step 4 (build_tables.py) on a small run made up here. M1 and L1 unchanged.

# D1 cases: (title, publication date the page gives, held?). The rule (notebook, section 2.4): a title naming a quarter
# or half-year that ended more than TITLE_PERIOD_MAX_DAYS (92) days before the page's date is a date conflict, held.
TITLE_CASES = [
    ("Q2 2026 Electronics Lead Times Report", "2026-10-15", True),       # Sourceability, republished with a new date
    ("Q3 2026 Electronics Lead Times Report", "2026-10-15", False),
    ("Q2 2026 Electronics Lead Times Report", "2026-07-14", False),      # its real date
    ("TrendForce: 3Q26 DRAM Revenue Rises 18%", "2026-11-25", False),
    ("TrendForce: 1Q26 DRAM Revenue Falls", "2026-11-25", True),
    ("NAND Flash Contract Prices to Rise in 1Q27", "2026-11-05", False),     # a forecast of a later quarter
    ("Samsung Reports Third Quarter 2026 Results", "2026-10-30", False),
    ("Samsung Reports First Quarter of 2026 Results", "2026-10-30", True),
    ("MLCC Outlook for 2H26", "2026-11-03", False),
    ("MLCC Outlook for 1H26", "2026-11-03", True),
    ("Memory Market in the First Half 2026", "2026-11-03", True),
    ("Second half of 2026 memory price outlook", "2026-11-03", False),
    ("H1 2026 PCB Market Review", "2026-11-03", True),
    ("Q4'26 server shipments: what to expect", "2026-11-03", False),
    ("2026 Semiconductor Outlook", "2026-11-03", False),                  # a bare year is not read
    ("Micron Starts Wafer Output at ID1 Fab", "2026-11-03", False),
    ("SK hynix Raises HBM4 Supply for 2027", "2026-11-03", False),
    ("TSMC Q3 Earnings Call Highlights", "2026-10-17", False),             # quarter without a year: not read
    ("Q1 2026 vs Q3 2026: Lead Times Compared", "2026-10-20", False),     # the latest period named counts
    ("DDR5 Prices Up 20% Quarter on Quarter", "2026-11-03", False),
    ("Intel 18A Yields Improve, Says CFO", "2026-11-03", False),
    ("Global Foundry Capacity Utilization Hits 90% in 4Q25", "2026-11-03", True),
]

# D2 text: a page that carries its article twice (as Sourceability pages did) and a normal page.
REPEATED_PAGE = "\n".join([
    "Lead times for automotive MCUs remain extended at 26 to 40 weeks across major suppliers.",
    "Allocation persists for older-node analog parts, and distributors report thin inventory.",
    "Short line.",
    "Subscribe to our newsletter",
    "Lead times for automotive MCUs remain extended at 26 to 40 weeks across major suppliers.",
    "Allocation persists for older-node analog parts, and distributors report thin inventory.",
    "Short line.",
])
NORMAL_PAGE = "\n".join([
    "DRAM contract prices rose 10% in the quarter as suppliers cut output of older products.",
    "Buyers expect further increases while HBM takes a larger share of wafer capacity.",
    "Analysts said inventory at module makers is below four weeks.",
])

# F1 records: (raw_entity, raw_suppliers, evidence, expected product_family). Rule 4.4 item 5: the fab of a supplier
# that makes memory only is a memory fab (Memory chips); other fabs stay Foundry services; a wafer term counts as a
# fab when the evidence names a fab (2026-11-02).
FAB_CASES = [
    ("F1a", "fab", "Micron", "Micron will expand fab capacity in Boise to add output next year.", "Memory chips"),
    ("F1b", "semiconductor fab", "SK hynix", "SK hynix is adding a semiconductor fab in Cheongju to raise output.", "Memory chips"),
    ("F1c", "semiconductor fab", "TSMC", "TSMC will build another semiconductor fab in Arizona to add capacity.", "Foundry services"),
    ("F1d", "fab", None, "A new fab in Dresden will add capacity for automotive chips.", "Foundry services"),
    ("F1e", "fab", "Samsung", "Samsung will add fab capacity in Pyeongtaek next year.", "Foundry services"),
    ("F1f", "wafer", "Micron", "Micron's ID1 fab is scheduled to begin wafer output next year, adding capacity.", "Memory chips"),
]


# AC records: a made-up week for the action rules of section 5.3 (as of 2026-11-10): each record is its own article
# from the source named. R1: supply tightening now, or a price rising now in a subcategory that also shows supply
# tightening now; R2: a price expected to rise, or rising now without that; both need two sources (or the trend,
# which a single made-up week does not have). A stated size alone gives no action.
def _ac(entity, signal, direction, timeframe, source, evidence, value=None, unit=None):
    return {"entity": entity, "signal": signal, "direction": direction, "timeframe": timeframe, "source": source,
            "evidence": evidence, "value": value, "unit": unit}


ACTION_RECORDS = [
    _ac("DRAM", "Price", "Increasing", "Current", "Source A", "DRAM contract prices are rising this month as supply stays short."),
    _ac("DRAM", "Price", "Increasing", "Current", "Source B", "Buyers report that DRAM prices keep climbing in November."),
    _ac("DRAM", "Availability", "Decreasing", "Current", "Source A", "DRAM is on allocation and availability is falling for most buyers."),
    _ac("HBM", "Price", "Increasing", "Forward", "Source A", "HBM prices are expected to rise next year."),
    _ac("HBM", "Price", "Increasing", "Forward", "Source B", "Analysts forecast higher HBM prices in 2027."),
    _ac("MLCC", "Price", "Increasing", "Current", "Source A", "MLCC prices are rising this quarter on higher material costs."),
    _ac("MLCC", "Price", "Increasing", "Current", "Source B", "Distributors say MLCC prices have gone up again this month."),
    _ac("PMIC", "Price", "Increasing", "Current", "Source A", "The supplier raised PMIC prices by 5% this month.", 5.0, "percent"),
    _ac("NAND Flash", "Price", "Decreasing", "Current", "Source A", "NAND Flash spot prices fell 4% this week.", 4.0, "percent"),
    _ac("Microcontrollers", "Lead Time", "Increasing", "Current", "Source A", "Lead times for microcontrollers are lengthening this month."),
    _ac("Microcontrollers", "Lead Time", "Increasing", "Current", "Source B", "Microcontroller lead times have stretched again, distributors say."),
]
# (code, product_family, signal_type, timeframe, expected action, expected rule, what it shows)
ACTION_CHECKS = [
    ("AC1", "DRAM", "Price", "Current", "PROCURE_EARLY", "R1", "price rising now, two sources, supply tight in the subcategory"),
    ("AC2", "DRAM", "Availability", "Current", "MONITOR", "R5", "availability falling now, one source"),
    ("AC3", "HBM", "Price", "Forward", "NEGOTIATE", "R2", "price expected to rise, two sources (supply tight in the subcategory)"),
    ("AC4", "MLCC", "Price", "Current", "NEGOTIATE", "R2", "price rising now, two sources, no supply tightening in the subcategory"),
    ("AC5", "PMIC", "Price", "Current", "MONITOR", "R5", "price rising now, one source with a stated size"),
    ("AC6", "NAND Flash", "Price", "Current", "MONITOR", "R5", "price falling now, one source with a stated size"),
    ("AC7", "Microcontrollers (MCU)", "Lead Time", "Current", "PROCURE_EARLY", "R1", "lead time lengthening now, two sources"),
]


def offline():
    # D1: the notebook's own title-period function.
    code = notebook_cell("def _title_period_end")
    ns = {"re": re, "pd": pd}
    exec(code[code.index("TITLE_PERIOD_MAX_DAYS"):code.index("def _evaluate_publication_date")], ns)
    wrong = []
    for title, published, expected in TITLE_CASES:
        end = ns["_title_period_end"](title)
        held = bool(end and (date.fromisoformat(published) - end).days > ns["TITLE_PERIOD_MAX_DAYS"])
        if held != expected:
            wrong.append(f"{title} ({published}): {'held' if held else 'kept'}")
    check("D1a", "Q2 2026 lead-time report dated 2026-10-15 held (DATE_CONFLICT)", "Q2 2026 Electronics Lead Times Report (2026-10-15): kept" not in wrong)
    check("D1b", f"all {len(TITLE_CASES)} title cases held or kept as expected", not wrong, "; ".join(wrong))

    # D2: the notebook's own cleaning function.
    ns = {"re": re}
    exec(notebook_cell("def clean_article_text"), ns)
    result = ns["clean_article_text"](REPEATED_PAGE)
    lines = result["cleaned_text"].split("\n")
    check("D2a", "repeated lines of 40+ characters removed", result["duplicate_lines_removed"] == 2, f"{result['duplicate_lines_removed']} removed")
    check("D2b", "no repeated long line left; short lines kept", len([l for l in lines if len(l) >= 40]) == len({l for l in lines if len(l) >= 40})
          and lines.count("Short line.") == 2, " | ".join(lines))
    normal = ns["clean_article_text"](NORMAL_PAGE)
    check("D2c", "a page without repeats is unchanged", normal["duplicate_lines_removed"] == 0 and normal["cleaned_text"] == NORMAL_PAGE)

    # M1: Step 4's own magnitude function.
    source_code = (PROJECT / "Spec/step4/build_tables.py").read_text()
    start = source_code.index("def none_if_nan")
    end = source_code.index("# ----------------------------------------------------------------------------- L1")
    ns = {"math": __import__("math")}
    exec(source_code[start:end], ns)
    m = ns["magnitude_from_model"]
    cases = [("M1a", (5.0, "percent", None, "Increasing"), "+5%"),
             ("M1b", (52.0, "weeks", None, "Increasing"), "52 weeks"),
             ("M1c", (50000.0, "units", "wafers per month", "Increasing"), "50,000 wafers per month"),
             ("M1d", (5.0, "units", "fabs a year", "Increasing", "2017-2024"), "+5 fabs a year"),
             ("M1e", (33.0, "percent", None, "Decreasing"), "-33%"),
             ("M1f", (40.0, "weeks", None, "Increasing", None, "change"), "+40 weeks"),
             ("M1g", (20.0, "percent", None, "Increasing", None, "level"), "20%"),
             ("M1h", (12.5, "times", None, "Increasing"), "12.5x"),
             ("M1i", (16.0, "weeks", None, "Increasing", None, "level", 14.0, 18.0), "14-18 weeks"),
             ("M1j", (6.5, "percent", None, "Increasing", None, "change", 3.0, 10.0), "+3-10%"),
             ("M1k", (15.5, "usd", None, "Decreasing", None, "change", 13.0, 18.0, 30.0), "-$13-18 (to $30)")]
    for code_, args, expected in cases:
        got = m(*args)
        check(code_, f"magnitude {args[:2]} -> {expected}", got == expected, f"got {got}")


    # L1: Step 4's own signal_type function no longer relabels (the relabel kept the direction and turned
    # "on allocation, lead times 24 to 52 weeks" into Lead Time Decreasing, an easing signal).
    ns = {}
    rules = (PROJECT / "Spec/step4/contract_rules.py").read_text()
    exec(rules[:rules.index("# --------------------------------------------------------------------------- 4.3")], ns)
    got = ns["signal_type"]("Availability", "SSD lines remain on allocation, with lead times ranging from 24 to 52 weeks")
    check("L1a", "Availability with a lead time in the evidence stays Availability", got[0] == "Availability", f"got {got[0]}")
    check("L1b", "'LeadTime' is still spelled 'Lead Time'", ns["signal_type"]("LeadTime", "")[0] == "Lead Time")


    # F1 and AC: the current Step 4 (build_tables.py) on a small run made up here, week 2026-W45: one article per
    # record; F1 reads the records' product family, AC the actions of the resulting events (section 5.3).
    import subprocess, tempfile
    rows = [{"code": code_, "entity": entity, "suppliers": supplier, "evidence": evidence, "signal": "Capacity",
             "direction": "Increasing", "timeframe": "Forward", "source": "Test source"}
            for code_, entity, supplier, evidence, _ in FAB_CASES] + ACTION_RECORDS
    with tempfile.TemporaryDirectory() as tmp:
        run, dest = Path(tmp) / "run", Path(tmp) / "tables"
        run.mkdir()
        raw, arts, chunks, pages = [], [], [], []
        for n, row in enumerate(rows, start=1):
            aid, cid = f"WEB{n:03d}", f"WEB{n:03d}_C01"
            arts.append({"article_id": aid, "candidate_id": f"T{n}", "source": row["source"], "source_name": row["source"],
                         "title": f"Test article {n}", "source_url": f"https://example.com/{n}",
                         "publication_date": "2026-11-03", "late": False, "cleaned_text": row["evidence"]})
            pages.append({"candidate_id": f"T{n}", "source_name": row["source"], "checkpoint_status": "PASS"})
            chunks.append({"chunk_id": cid, "article_id": aid, "chunk_text": row["evidence"]})
            raw.append({"record_id": f"{cid}_R01", "article_id": aid, "chunk_id": cid, "source": row["source"],
                        "article_title": f"Test article {n}", "source_url": f"https://example.com/{n}",
                        "publication_date": "2026-11-03", "raw_entity": row["entity"], "raw_signal": row["signal"],
                        "raw_direction": row["direction"], "raw_driver": row["evidence"], "evidence": row["evidence"],
                        "confidence": "High", "evidence_found": True, "extraction_method": "LLM_OPENAI", "model_name": "test",
                        "extraction_timestamp": "2026-11-09T00:00:00+00:00", "run_id": "test-run", "schema_version": "03B-v7",
                        "evidence_match_status": "EXACT_MATCH", "timeframe": row["timeframe"],
                        "magnitude_value": row.get("value"), "magnitude_unit": row.get("unit"), "reference_period": None,
                        "raw_suppliers": row.get("suppliers"), "raw_driver_class": "Supply_Capacity",
                        "raw_lifecycle_status": None, "raw_signal_role": "reported", "raw_comparison_base": None,
                        "raw_magnitude_counted": None, "raw_magnitude_kind": "change" if row.get("value") else None,
                        "raw_magnitude_low": None, "raw_magnitude_high": None, "raw_magnitude_to": None})
        pd.DataFrame(raw).to_csv(run / "03B_web_intelligence_raw_openai.csv", index=False)
        pd.DataFrame(arts).to_csv(run / "01_web_articles_staging.csv", index=False)
        pd.DataFrame(pages).to_csv(run / "00I_public_access_and_date_filter_log.csv", index=False)
        pd.DataFrame(chunks).to_csv(run / "02_web_chunks.csv", index=False)
        (run / "run_manifest_discovery.json").write_text(json.dumps({
            "run_id": "test-run", "reporting_week": "2026-W45", "pipeline_phase": "test",
            "publication_start_date": "2026-11-02", "publication_end_date": "2026-11-08"}))
        out = subprocess.run([sys.executable, str(PROJECT / "Spec/step4/build_tables.py"), str(PROJECT), str(run), str(dest)],
                             capture_output=True, text=True)
        record_file = dest / "cumulative" / "record.csv"
        if out.returncode != 0 or not record_file.exists():
            check("F1", "Step 4 on the made-up run (memory fabs, action rules)", False, (out.stdout + out.stderr).strip()[-300:])
            return
        family = pd.read_csv(record_file).set_index("record_id").product_family
        for n, (code_, entity, supplier, evidence, expected) in enumerate(FAB_CASES, start=1):
            got = family.get(f"WEB{n:03d}_C01_R01")
            check(code_, f"{entity} of {supplier or 'no supplier'} -> {expected}", got == expected, f"got {got}")
        events = pd.read_csv(dest / "cumulative" / "event.csv")
        for code_, product, signal, timeframe, action, rule, name in ACTION_CHECKS:
            hit = events[(events.product_family == product) & (events.signal_type == signal) & (events.timeframe == timeframe)]
            got = (hit.recommended_action.iloc[0], hit.action_rule_id.iloc[0], int(hit.source_count.iloc[0])) if len(hit) == 1 else f"{len(hit)} events"
            check(code_, f"{name} -> {action} ({rule})", len(hit) == 1 and got[:2] == (action, rule), f"got {got}")


# ----------------------------------------------------------------------------- prompt test (Cell 16B output)
def prompt(path):
    frame = pd.read_csv(path)
    new = frame[frame["run"] == "new prompt"]
    if "raw_magnitude_kind" not in new.columns:
        print("This 03E file has no raw_magnitude_kind column: it was not made with schema 03B-v6.")
    chunks = set(frame.chunk_id)      # every chunk of the test (one with no new record still counts as tested)

    def rows(chunk, text=None):
        part = new[new.chunk_id == chunk]
        if text:
            part = part[part.evidence.str.contains(text, case=False, na=False, regex=False)]
        return part

    def role(code_, chunk, text, expected, absent_ok=False, name=""):
        if chunk not in chunks:
            return check(code_, name, None, f"{chunk} not in the test")
        part = rows(chunk, text)
        if part.empty:
            return check(code_, name, True if absent_ok else None, "not extracted" if absent_ok else f"no record with '{text}'")
        roles = set(part.raw_signal_role)
        check(code_, name, roles <= set(expected), f"{chunk}: {sorted(roles)}")

    role("R1", "WEB007_C01", "prioritiz", {"reported"}, name="Q3 report: HBM priority restricts conventional DRAM -> reported")
    role("R2", "WEB003_C02", "preferred customer", {"reported"}, name="hyperscalers absorb DRAM/NAND capacity -> reported")
    role("R3", "WEB008_C02", "legacy DRAM", {"reported"}, name="Q2 report: legacy DRAM/DDR4 undersupplied -> reported")
    role("R4", "WEB008_C05", "firmer pricing", {"reported"}, name="Q2 report: PMIC and passives firmer pricing -> reported")
    role("R5", "WEB006_C01", "labor dispute", {"reported"}, name="Micron labor dispute -> reported")
    role("R6", "WEB040_C01", None, {"reported"}, name="Elon Musk on DRAM/HBM shortage -> reported")
    role("R7", "WEB051_C01", None, {"background"}, absent_ok=True, name="YouTuber aside -> background")
    role("R8", "WEB061_C01", "memory", {"background"}, absent_ok=True, name="Qualcomm job cuts (Tom's) -> background")
    role("R9", "WEB141_C01", "memory", {"background"}, absent_ok=True, name="Qualcomm job cuts (Evertiq) -> background")
    role("R10", "WEB018_C02", "memory chip shortage", {"background"}, absent_ok=True, name="Lisa Su interview aside -> background")
    role("R11", "WEB003_C05", "franchise", {"background"}, absent_ok=True, name="distributor self-promotion -> background")
    role("R12", "WEB166_C02", "warning signs", {"background"}, absent_ok=True, name="advice to buyers -> background")
    role("R13", "WEB081_C04", None, {"historical"}, absent_ok=True, name="Fadu testimony -> historical")

    if "WEB043_C01" in chunks:
        kit = rows("WEB043_C01", "$400")
        check("P1", "DDR5 6000 kit $400 -> $450: no Price record", kit[kit.raw_signal == "Price"].empty, f"{len(kit)} record(s)")
        trend = rows("WEB043_C01", "500%")
        check("P2", "RAM +500% since last year kept, with comparison_base",
              (not trend.empty) and trend.raw_comparison_base.notna().any(), f"{len(trend)} record(s)")
    else:
        check("P1", "DDR5 6000 kit price", None, "WEB043_C01 not in the test"); check("P2", "RAM +500%", None, "")
    if "WEB019_C03" in chunks:
        gpu = rows("WEB019_C03")
        price = gpu[(gpu.raw_signal == "Price") & gpu.raw_entity.str.contains("5090", na=False)]
        check("P3", "RTX 5090 selling price (Chinese text): no Price record", price.empty, f"{len(price)} record(s)")
    else:
        check("P3", "RTX 5090 price", None, "WEB019_C03 not in the test")
    if "WEB130_C01" in chunks:
        ratio = rows("WEB130_C01", "20 times more")
        bad = ratio[(ratio.raw_signal == "Price") & ratio.magnitude_value.notna()]
        check("P4", "SSDs cost 20 times more than hard drives: no Price size (rule 35)", bad.empty, f"{len(bad)} record(s)")
    else:
        check("P4", "SSD vs HDD cost", None, "WEB130_C01 not in the test")
    if "WEB083_C03" in chunks:
        ratio = rows("WEB083_C03", "approximately double")
        bad = ratio[(ratio.raw_signal == "Price") & ratio.magnitude_value.notna()]
        check("P5", "SOCAMM2 prices about double conventional substrates: no Price size (rule 35)", bad.empty, f"{len(bad)} record(s)")
    else:
        check("P5", "SOCAMM2 vs conventional price", None, "WEB083_C03 not in the test")

    def kind(code_, chunk, value, expected, name):
        part = rows(chunk)
        part = part[part.magnitude_value.sub(value).abs() < 1e-6] if "magnitude_value" in part else part.iloc[:0]
        if part.empty or "raw_magnitude_kind" not in part:
            return check(code_, name, None, f"no record with magnitude {value:g} in {chunk}")
        kinds = set(part.raw_magnitude_kind.dropna())
        check(code_, name, kinds == {expected}, f"{sorted(kinds)}")

    kind("K1", "WEB007_C02", 52, "level", "lead times reached 52 weeks -> level")
    kind("K2", "WEB048_C03", 5, "change", "four to nine fabs a year -> 5, change")
    kind("K3", "WEB005_C04", 50000, "level", "50,000 wafers per month -> level")
    kind("K4", "WEB009_C01", 20, "change", "4Q DRAM contract prices +20% QoQ -> change")

    def signal(code_, chunk, text, expected, name, absent_ok=False):
        """Records whose evidence holds text must all carry the expected signal (None: there must be none)."""
        if chunk not in chunks:
            return check(code_, name, None, f"{chunk} not in the test")
        part = rows(chunk, text)
        if expected is None:
            return check(code_, name, part.empty, f"{len(part)} record(s): {sorted(set(part.raw_signal))}")
        if part.empty:
            return check(code_, name, True if absent_ok else None, "not extracted" if absent_ok else f"no record with '{text}'")
        got = set(part.raw_signal)
        check(code_, name, expected in got and got <= {expected, "Lead Time", "Price"}, f"{chunk}: {sorted(got)}")

    signal("C1", "WEB002_C05", "ID1", "Capacity", "Micron ID1 fab output mid-2027 -> Capacity")
    signal("C2", "WEB002_C05", "largely committed", "Availability", "2027 output largely committed -> Availability")
    signal("C3", "WEB003_C03", "reduced production", "Capacity", "suppliers reduced production of mature memory -> Capacity")
    signal("C4", "WEB003_C03", "70%", "Availability", "Samsung could fulfill 70% of DRAM orders -> Availability")
    signal("C5", "WEB001_C02", "yield loss", "Availability", "yield loss -> tighter allocations -> Availability")
    signal("C6", "WEB006_C01", "half of customer CPU demand", "Availability", "Intel meets half of CPU demand -> Availability")
    signal("C7", "WEB007_C01", "prioritiz", "Capacity", "HBM priority restricts conventional DRAM -> Capacity")
    if "WEB012_C01" in chunks:
        demand = rows("WEB012_C01", "demand for server CPUs has grown")
        bad = demand[demand.raw_signal == "Availability"]
        check("C8", "demand for server CPUs grew -> no Availability record", bad.empty, f"{len(bad)} Availability record(s)")
        ship = rows("WEB012_C01", "increasing shipments")
        check("C9", "suppliers increasing CPU shipments -> Capacity, not Availability",
              (not ship.empty) and "Availability" not in set(ship.raw_signal) if not ship.empty else None,
              f"{sorted(set(ship.raw_signal))}")
    else:
        check("C8", "server CPU demand", None, "WEB012_C01 not in the test"); check("C9", "CPU shipments", None, "")

    def unit(code_, chunk, text, value, name):
        part = rows(chunk, text) if chunk in chunks else None
        if part is None or part.empty:
            return check(code_, name, None, f"no record with '{text}' in {chunk}")
        hit = part[part.magnitude_value.sub(value).abs() < 1e-6]
        check(code_, name, (not hit.empty) and set(hit.magnitude_unit) == {"times"}, f"{part[['magnitude_value', 'magnitude_unit']].values.tolist()}")

    unit("T1", "WEB007_C03", "12.5x", 12.5, "DRAM prices climbed 12.5x -> 12.5, times")
    unit("T2", "WEB011_C02", "2.5 times", 2.5, "capacity to 2.5 times -> 2.5, times")
    unit("T3", "WEB011_C02", "triple", 3, "triple production capacity -> 3, times")
    for code_, chunk, text, name in (("T4", "WEB052_C06", "bit density", "30% greater bit density per wafer -> no Capacity record"),
                                     ("T5", "WEB045_C03", "dies per wafer", "dies per wafer up 20% -> no Capacity record"),
                                     ("T6", "WEB052_C04", "bits per wafer", "CXMT one-third as many bits per wafer -> no Capacity record"),
                                     ("T7", "WEB130_C01", "per drive", "storage capacity per drive -> 40% not a Capacity size")):
        if chunk not in chunks:
            check(code_, name, None, f"{chunk} not in the test"); continue
        part = rows(chunk, text)
        if code_ == "T7":   # the same sentence names new production lines, which are Capacity; only the 40% is a spec
            part = part[part.magnitude_value.sub(40).abs() < 1e-6]
        check(code_, name, part[part.raw_signal == "Capacity"].empty, f"{sorted(set(part.raw_signal))}")

    def span(code_, chunk, text, low, high, name):
        if chunk not in chunks or "raw_magnitude_low" not in new.columns:
            return check(code_, name, None, f"{chunk} not in the test or no range columns (schema before 03B-v7)")
        part = rows(chunk, text)
        if part.empty:
            return check(code_, name, None, f"no record with '{text}'")
        ok = ((part.raw_magnitude_low.sub(low).abs() <= 1) & (part.raw_magnitude_high.sub(high).abs() <= 1)
              & (part.magnitude_unit == "weeks")).any()
        check(code_, name, bool(ok), f"{part[['raw_magnitude_low', 'raw_magnitude_high', 'magnitude_unit']].values.tolist()}")

    span("Q1", "WEB007_C03", "14 to 18 weeks", 14, 18, "standard MLCC 14 to 18 weeks -> low 14, high 18")
    span("Q2", "WEB007_C03", "five to 10 months", 22, 43, "high-spec MLCC five to 10 months -> 22 to 43 weeks")
    span("Q3", "WEB007_C03", "24 to 52 weeks", 24, 52, "SSD lead times 24 to 52 weeks -> low 24, high 52")

    def from_to(code_, chunk, text, change, to, name):
        if chunk not in chunks or "raw_magnitude_to" not in new.columns:
            return check(code_, name, None, f"{chunk} not in the test or no magnitude_to column (schema before 03B-v7)")
        part = rows(chunk, text)
        part = part[part.magnitude_value.notna()]
        if part.empty:
            return check(code_, name, None, f"no record with a size and '{text}'")
        ok = ((part.raw_magnitude_to.sub(to).abs() < 1e-6) & (part.raw_magnitude_kind == "change")
              & (part.magnitude_value.between(change[0], change[1]))).any()
        check(code_, name, bool(ok), f"{part[['magnitude_value', 'raw_magnitude_low', 'raw_magnitude_high', 'raw_magnitude_to', 'raw_magnitude_kind']].values.tolist()}")

    from_to("D1", "WEB081_C05", "$43", (13, 18), 30, "SSD controllers from $43-$48 to $30 -> change 13-18, to 30")
    from_to("D2", "WEB048_C03", "four fabs", (5, 5), 9, "from four fabs a year to nine -> change 5, to 9")


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "offline"
    if mode == "offline":
        offline()
    elif mode == "prompt" and len(sys.argv) > 2:
        prompt(sys.argv[2])
    else:
        sys.exit(__doc__)
    pd.set_option("display.width", 200); pd.set_option("display.max_colwidth", 90)
    table = pd.DataFrame(results, columns=["check", "result", "what", "detail"])
    print(table.to_string(index=False))
    print(f"\n{(table.result == 'PASS').sum()} PASS, {(table.result == 'FAIL').sum()} FAIL, {(table.result == 'MISSING').sum()} MISSING")
