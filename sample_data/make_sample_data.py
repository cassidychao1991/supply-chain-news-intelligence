"""Write the made-up sample files of this repository.

Usage: python sample_data/make_sample_data.py

Everything written here is invented for the demonstration: the news sources, the companies, the articles and the
numbers. Nothing comes from a real article or from the project's real reference tables.

Writes:
  Key Master/Keyword_Master_sample.xlsx   a small Keyword Master with the sheets and columns the code reads
  Key Master/Source_Master_sample.xlsx    a Source Master with three made-up sources (reserved .example domains)
  sample_data/run/                        one reporting week (2026-W45) as the pipeline hands it to Step 4:
                                          00I (page checks), 01 (articles), 02 (article parts), 03B (extracted
                                          records), the processing log and the run manifest

The 03B records were written by hand in the shape the extraction model returns (schema 03B-v7). Each one quotes a
sentence of its made-up article, except one whose quote is deliberately not in the text, to show the evidence check.
Step 4 is then run on this folder by the real code (see sample_data/README.md).
"""
import json
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parents[1]
MASTERS = REPO / "Key Master"
RUN = REPO / "sample_data" / "run"
RUN_ID = "sample-run-2026-W45"
WEEK, START, END = "2026-W45", "2026-11-02", "2026-11-08"
NOTE = "Made-up sample row"

# ----------------------------------------------------------------------------- Keyword Master (sample)
ENTITIES = [
    # Category, Subcategory, Canonical Keyword, Synonyms, weight, lead-time table subcategory
    ("Memory", "DRAM", "DRAM", "dynamic random access memory; DDR4; DDR5", 5, "DRAM"),
    ("Memory", "DRAM", "HBM", "high bandwidth memory", 3, "No lead-time data"),
    ("Memory", "Flash", "NAND Flash", "NAND flash memory; 3D NAND", 4, "Flash memory"),
    ("Memory", "Flash", "NOR Flash", "NOR flash memory", 4, "Flash memory"),
    ("Memory", "Flash", "Storage solutions", "SSD; solid state drive", 3, "Flash memory"),
    ("Memory", "Memory (general)", "Memory chips", "memory chip; memory; memory IC", 3, "No lead-time data"),
    ("Semiconductors", "Microcontrollers & Processors", "Microcontrollers (MCU)", "microcontroller; MCU", 5, "Microcontrollers"),
    ("Semiconductors", "Microcontrollers & Processors", "FPGA", "field programmable gate array", 5, "Programmable logic"),
    ("Semiconductors", "Power & Analog", "PMIC", "power management IC", 4, "Power management"),
    ("Semiconductors", "Power & Analog", "Power MOSFET", "MOSFET", 4, "Discretes"),
    ("Semiconductors", "Foundry & Advanced Packaging", "Foundry services",
     "foundry; foundry capacity; fab; wafer fab; semiconductor fab; semiconductor manufacturing; semiconductor production; "
     "semiconductor fabrication; semiconductor capacity; chip manufacturing; chip production; chipmaking; IC manufacturing", 2,
     "No lead-time data"),
    ("Semiconductors", "Foundry & Advanced Packaging", "Wafers", "wafer; silicon wafer; 300mm wafer", 2, "No lead-time data"),
    ("Semiconductors", "Foundry & Advanced Packaging", "Advanced packaging", "chip packaging; 2.5D packaging", 2, "No lead-time data"),
    ("Passives", "Capacitors", "MLCC", "multilayer ceramic capacitor; ceramic capacitor", 5, "Ceramic capacitors"),
    ("Passives", "Capacitors", "Tantalum capacitors", "tantalum capacitor", 5, "Tantalum capacitors"),
    ("Passives", "Resistors & Inductors", "Chip resistors", "chip resistor; thick film resistor; resistor", 4, "Resistors"),
    ("Passives", "Resistors & Inductors", "Inductors", "inductor; power inductor", 4, "Inductors"),
    ("Passives", "Passives (general)", "Passive components", "passive component; passives", 3, "No lead-time data"),
    ("Printed Circuit Boards", "Bare Boards", "PCB", "printed circuit board; multilayer board; bare board", 4, "Printed circuit boards"),
    ("Printed Circuit Boards", "Bare Boards", "HDI PCB", "HDI printed circuit board; HDI board; high density interconnect", 4, "Printed circuit boards"),
    ("Printed Circuit Boards", "Substrates & Laminates", "IC substrates", "IC substrate; ABF substrate", 3, "No lead-time data"),
    ("Printed Circuit Boards", "Substrates & Laminates", "Copper clad laminate", "CCL; laminate", 3, "No lead-time data"),
]
SIGNALS = [
    ("Price", "pricing; price increase; price hike; price cut; quote"),
    ("Lead Time", "lead times; delivery time"),
    ("Availability", "shortage; allocation; supply constraint; tight supply"),
    ("Capacity", "capacity expansion; output; production cut"),
    ("Lifecycle", "end of life; EOL; last time buy; not recommended for new designs"),
]
DRIVERS = [
    ("Demand", "AI demand", "AI server; data center demand"),
    ("Geopolitical_Trade", "Tariffs", "tariff; export control"),
    ("Raw_Material", "Raw material costs", "copper price; palladium; nickel"),
]
SUPPLIERS = [
    # group, supplier, aliases, do not confuse with, note
    ("Memory", "Micron", "Micron Technology", None, "Real company; listed so the rule tests of Spec/tests run"),
    ("Memory", "SK Hynix", "SK hynix", None, "Real company; listed so the rule tests of Spec/tests run"),
    ("Memory", "Samsung", "Samsung Electronics", None, "Real company; listed so the rule tests of Spec/tests run"),
    ("Semiconductor", "Samsung", "Samsung Electronics", None, "Listed in two groups: it makes memory and runs a foundry"),
    ("Semiconductor", "TSMC", "Taiwan Semiconductor Manufacturing", None, "Real company; listed so the rule tests of Spec/tests run"),
    ("Memory", "Northwind Memory", "Northwind", None, "Invented company, used by the sample articles"),
    ("Semiconductor", "Halden Semiconductor", "Halden", None, "Invented company, used by the sample articles"),
    ("Passives", "Kestrel Passives", "Kestrel", None, "Invented company, used by the sample articles"),
    ("PCB", "Arroyo Circuits", "Arroyo", None, "Invented company, used by the sample articles"),
]
CONTROLLED = {
    "Signal Type": ["Price", "Lead Time", "Availability", "Capacity", "Lifecycle"],
    "Direction": ["Increasing", "Decreasing", "Stable", "Unknown"],
    "Timeframe": ["Current", "Forward", "Historical"],
    "Driver Class": ["Demand", "Supply_Capacity", "Technology_Manufacturing", "Raw_Material", "Geopolitical_Trade", "Unknown"],
    "Lifecycle Status": ["Active", "Delay", "NRND", "EOL", "LTB", "Unknown"],
    "Include / Exclude": ["Include", "Exclude"],
}


def keyword_master():
    columns = ["Layer", "Category", "Subcategory", "Canonical Keyword", "Synonyms / Search Terms", "Signal Type",
               "Weight (1-5)", "Include / Exclude", "Source Basis", "Notes", "Affects Category"]
    rows = [["Entity", cat, sub, key, syn, None, weight, "Include", "Sample", NOTE, None] for cat, sub, key, syn, weight, _ in ENTITIES]
    rows += [["Signal", "Signal", "Market signal", key, syn, key, None, "Include", "Sample", NOTE, None] for key, syn in SIGNALS]
    rows += [["Driver", cat, "Driver", key, syn, None, None, "Include", "Sample", NOTE, "All"] for cat, key, syn in DRIVERS]
    rows += [["Entity", "Out of scope", "Consumer products", "Smartphones", "smartphone; game console", None, None, "Exclude",
              "Sample", "An excluded term: a record naming it stays Unmapped", None]]
    readme = [
        ["Sample Keyword Master", "A small made-up vocabulary with the sheets and columns the pipeline reads. It is not the "
                                  "project's Keyword Master, which belongs to the project and is not published."],
        ["Sheets", "Keyword_Master (terms by layer), Component_Taxonomy (product hierarchy), Suppliers, Controlled_Values"],
        ["Layers", "Entity = a component or product; Signal = what moves (price, lead time, ...); Driver = why it moves"],
        ["Include / Exclude", "Only Include rows are matched. An entity that names an Exclude term is left Unmapped."],
        ["Fallback Rule", "Terms of Memory (general) and Passives (general), and the keyword Storage solutions, apply only "
                          "when no more specific term is named."],
        ["Matching", "Whole words, singular or plural, hyphens read as spaces; the longest term wins."],
    ]
    taxonomy = pd.DataFrame([[cat, sub, lead, key, syn, weight] for cat, sub, key, syn, weight, lead in ENTITIES],
                            columns=["Level 1", "Level 2", "Lead Time Table Subcategory", "Canonical Term",
                                     "Synonyms / Search Terms", "Default Weight"])
    suppliers = pd.DataFrame([[group, name, "Include", "Sample", note, aliases, confuse] for group, name, aliases, confuse, note in SUPPLIERS],
                             columns=["Supplier Group", "Supplier", "Include / Exclude", "Source Basis", "Notes",
                                      "Aliases / Search Terms", "Do Not Confuse With"])
    controlled = pd.DataFrame([[field, value] for field, values in CONTROLLED.items() for value in values],
                              columns=["Controlled Field", "Allowed Value"])
    with pd.ExcelWriter(MASTERS / "Keyword_Master_sample.xlsx") as book:
        pd.DataFrame(readme).to_excel(book, sheet_name="README", index=False, header=False)
        pd.DataFrame(rows, columns=columns).to_excel(book, sheet_name="Keyword_Master", index=False)
        taxonomy.to_excel(book, sheet_name="Component_Taxonomy", index=False)
        suppliers.to_excel(book, sheet_name="Suppliers", index=False)
        controlled.to_excel(book, sheet_name="Controlled_Values", index=False)


# ----------------------------------------------------------------------------- Source Master (sample)
SOURCES = [
    ("SRC001", "Component Market Review", "componentmarketreview.example", "Trade news", "Memory; Semiconductors"),
    ("SRC002", "Board & Chip Daily", "boardchipdaily.example", "Trade news", "Semiconductors; PCB"),
    ("SRC003", "Passive Parts Weekly", "passivepartsweekly.example", "Trade news", "Passives"),
    ("SRC004", "Fab Line News", "fablinenews.example", "Trade news", "Semiconductors; PCB"),
]


def source_master():
    columns = ["Source", "Domain", "Source Type", "Commodity Coverage", "Price Intelligence", "Lead Time Intelligence",
               "Market Dynamics", "Lifecycle", "Primary vs Secondary", "Update Frequency", "Access", "Live-feed Priority",
               "Why It Is Used", "Evidence", "News Entry URLs", "Pilot Scope", "Pilot Status"]
    rows = [[name, domain, kind, coverage, "Yes", "Yes", "Yes", "Some", "Secondary", "Daily", "Public", "P1", NOTE, None,
             f"https://{domain}/news/; https://{domain}/feed/", "Yes", "Sample"] for _, name, domain, kind, coverage in SOURCES]
    readme = [["Sample Source Master", "Four made-up news sources on reserved .example domains, so a run reads nothing. Replace "
                                       "the rows with public news sites you are allowed to read; check each site's terms and "
                                       "robots rules first. The pipeline reads public pages only."],
              ["Columns the pipeline needs", "Source, Domain, Live-feed Priority, Access, News Entry URLs (separated by ;), Pilot Scope"],
              ["Pilot Scope", "Only rows with Yes are read by the daily collection."]]
    with pd.ExcelWriter(MASTERS / "Source_Master_sample.xlsx") as book:
        pd.DataFrame(rows, columns=columns).to_excel(book, sheet_name="Source_Master", index=False)
        pd.DataFrame(readme).to_excel(book, sheet_name="README", index=False, header=False)


# ----------------------------------------------------------------------------- one made-up week
def rec(entity, signal, direction, timeframe, evidence, driver_class="Unknown", suppliers=None, value=None, unit=None,
        kind=None, low=None, high=None, to=None, counted=None, period=None, base=None, role="reported", lifecycle=None,
        driver=None, confidence="High", found=True):
    return dict(entity=entity, signal=signal, direction=direction, timeframe=timeframe, evidence=evidence,
                driver_class=driver_class, suppliers=suppliers, value=value, unit=unit, kind=kind, low=low, high=high, to=to,
                counted=counted, period=period, base=base, role=role, lifecycle=lifecycle, driver=driver,
                confidence=confidence, found=found)


ARTICLES = [
    ("SRC001", "2026-11-02", "DRAM contract prices climb for a third month", "dram-contract-prices-climb", [
        "DRAM contract prices rose 8% in October, the third monthly increase in a row, according to distributors surveyed for this review.",
        "Northwind Memory has placed several DDR4 parts on allocation, and buyers report that availability is falling for standard server modules.",
        "Lead times for DDR4 modules have lengthened to 18 to 22 weeks.",
        "Purchasing managers said they expect little relief before spring.",
    ], [
        rec("DRAM", "Price", "Increasing", "Current", 0, "Supply_Capacity", value=8, unit="percent", kind="change",
            base="previous month", driver="Supply stays short"),
        rec("DDR4", "Availability", "Decreasing", "Current", 1, "Supply_Capacity", suppliers="Northwind Memory",
            driver="Parts placed on allocation"),
        rec("DDR4 modules", "Lead Time", "Increasing", "Current", 2, "Supply_Capacity", value=20, unit="weeks", kind="level",
            low=18, high=22),
    ]),
    ("SRC002", "2026-11-03", "Module makers warn of tighter DRAM supply", "module-makers-warn-dram-supply", [
        "Module makers say DRAM prices keep climbing in November as chip suppliers move wafer capacity to high bandwidth memory.",
        "Two distributors told Board & Chip Daily that DRAM is on allocation for most customers.",
        "Prices for HBM are expected to rise again in 2027 as new AI server programs start.",
    ], [
        rec("DRAM", "Price", "Increasing", "Current", 0, "Supply_Capacity", driver="Wafer capacity moved to high bandwidth memory"),
        rec("DRAM", "Availability", "Decreasing", "Current", 1, "Supply_Capacity", driver="On allocation"),
        rec("HBM", "Price", "Increasing", "Forward", 2, "Demand", period="2027", driver="New AI server programs"),
    ]),
    ("SRC001", "2026-11-04", "HBM buyers face higher 2027 quotes", "hbm-buyers-higher-2027-quotes", [
        "Analysts at a research firm forecast higher HBM prices in 2027, with quotes up 10% to 15% in early talks.",
        "Northwind Memory declined to comment.",
        "The firm added that NAND Flash spot prices fell 4% last week as retail demand stayed weak.",
    ], [
        rec("HBM", "Price", "Increasing", "Forward", 0, "Demand", value=12.5, unit="percent", kind="change", low=10, high=15,
            period="2027", confidence="Medium"),
        rec("NAND Flash", "Price", "Decreasing", "Current", 2, "Demand", value=4, unit="percent", kind="change",
            base="previous week", driver="Weak retail demand"),
    ]),
    ("SRC003", "2026-11-03", "MLCC prices edge up on material costs", "mlcc-prices-edge-up", [
        "MLCC prices are rising this quarter as palladium and nickel costs increase, Kestrel Passives said in a notice to distributors.",
        "The supplier raised list prices for automotive-grade tantalum capacitors by 5% from November 1.",
        "Delivery times for MLCC parts are unchanged at 12 weeks.",
    ], [
        rec("MLCC", "Price", "Increasing", "Current", 0, "Raw_Material", suppliers="Kestrel Passives",
            driver="Palladium and nickel costs"),
        rec("Tantalum capacitors", "Price", "Increasing", "Current", 1, "Raw_Material", suppliers="Kestrel Passives", value=5,
            unit="percent", kind="change"),
        rec("MLCC", "Lead Time", "Stable", "Current", 2, value=12, unit="weeks", kind="level"),
    ]),
    ("SRC002", "2026-11-05", "Distributors confirm another MLCC increase", "distributors-confirm-mlcc-increase", [
        "Distributors say MLCC prices have gone up again this month, the second rise since summer.",
        "Stock on the shelf is adequate and no allocation is in place for ceramic capacitors.",
        "One tantalum capacitor series from Kestrel Passives will reach end of life in March 2027, with last orders accepted until January 15.",
    ], [
        rec("MLCC", "Price", "Increasing", "Current", 0),
        rec("Ceramic capacitors", "Availability", "Stable", "Current", 1),
        rec("Tantalum capacitor series", "Lifecycle", "Unknown", "Forward", 2, suppliers="Kestrel Passives", period="March 2027",
            lifecycle="EOL"),
    ]),
    ("SRC002", "2026-11-04", "Microcontroller lead times stretch past 30 weeks", "microcontroller-lead-times-30-weeks", [
        "Lead times for 32-bit microcontrollers are lengthening this month and now exceed 30 weeks at Halden Semiconductor, according to two franchised distributors.",
        "Automotive customers are being asked to place orders two quarters ahead.",
        "Halden Semiconductor said demand from industrial customers remains strong.",
    ], [
        rec("32-bit microcontrollers", "Lead Time", "Increasing", "Current", 0, "Demand", suppliers="Halden Semiconductor",
            value=30, unit="weeks", kind="level"),
        # The quote below is not in the article ("is very strong" for "remains strong"): the evidence check drops it.
        rec("Microcontrollers", "Availability", "Decreasing", "Current",
            "Halden Semiconductor said demand from industrial customers is very strong.", "Demand",
            suppliers="Halden Semiconductor", found=False),
    ]),
    ("SRC001", "2026-11-06", "MCU delivery dates slip again", "mcu-delivery-dates-slip", [
        "Microcontroller lead times have stretched again, distributors told Component Market Review, with some parts quoted at 34 weeks.",
        "Power management ICs are easier to find: lead times for PMIC parts fell to 14 weeks from 20 weeks in the summer.",
    ], [
        rec("Microcontrollers", "Lead Time", "Increasing", "Current", 0, value=34, unit="weeks", kind="level"),
        rec("PMIC", "Lead Time", "Decreasing", "Current", 1, value=6, unit="weeks", kind="change", to=14, base="summer"),
    ]),
    ("SRC004", "2026-11-05", "Foundry adds mature-node capacity", "foundry-adds-mature-node-capacity", [
        "Halden Semiconductor will add 20,000 wafers per month of mature-node foundry capacity at its Dresden fab in 2027.",
        "The company said the expansion responds to long-term agreements with automotive customers.",
        "Equipment move-in is planned for the second quarter.",
    ], [
        rec("foundry capacity", "Capacity", "Increasing", "Forward", 0, "Supply_Capacity", suppliers="Halden Semiconductor",
            value=20000, unit="units", kind="change", counted="wafers per month", period="2027"),
    ]),
    ("SRC004", "2026-11-06", "PCB makers report longer deliveries for HDI boards", "pcb-makers-longer-deliveries-hdi", [
        "Arroyo Circuits said lead times for HDI printed circuit boards have doubled since September because of a shortage of copper clad laminate.",
        "The company expects copper clad laminate supply to stay tight through the first quarter of 2027.",
        "Prices for standard multilayer boards are stable.",
    ], [
        rec("HDI printed circuit boards", "Lead Time", "Increasing", "Current", 0, "Raw_Material", suppliers="Arroyo Circuits",
            value=2, unit="times", kind="change", base="September", driver="Shortage of copper clad laminate"),
        rec("copper clad laminate", "Availability", "Decreasing", "Forward", 1, "Raw_Material", period="Q1 2027"),
        rec("multilayer boards", "Price", "Stable", "Current", 2),
    ]),
    ("SRC003", "2026-11-07", "Resistor supply steady, says survey", "resistor-supply-steady-survey", [
        "A survey of 40 buyers found chip resistor availability unchanged in October.",
        "In 2024, by contrast, resistor lead times had reached 26 weeks during the last shortage.",
        "One buyer remarked that everything in passives feels calm compared with memory.",
    ], [
        rec("chip resistor", "Availability", "Stable", "Current", 0),
        rec("resistor", "Lead Time", "Increasing", "Current", 1, value=26, unit="weeks", kind="level", period="2024", role="historical"),
        rec("passives", "Availability", "Stable", "Current", 2, role="background"),
    ]),
    ("SRC001", "2026-11-07", "Optical module prices rise with data center builds", "optical-module-prices-rise", [
        "Prices for optical transceivers rose 12% last month as data center builds continued.",
        "Connector makers reported similar growth in orders.",
    ], [
        # No term of the sample Keyword Master names this product: the record stays Unmapped and is listed for review.
        rec("optical transceivers", "Price", "Increasing", "Current", 0, "Demand", value=12, unit="percent", kind="change",
            base="previous month"),
    ]),
    # Published the week before and collected late: Step 4 keeps a late article only when it joins an event of the week.
    ("SRC003", "2026-10-30", "Inductor prices set to fall next year", "inductor-prices-set-to-fall", [
        "Power inductor prices are expected to fall in early 2027 as new ferrite capacity starts up.",
    ], [
        rec("Power inductor", "Price", "Decreasing", "Forward", 0, "Supply_Capacity", period="early 2027"),
    ]),
]


def sample_run():
    RUN.mkdir(parents=True, exist_ok=True)
    names = {sid: (name, domain) for sid, name, domain, _, _ in SOURCES}
    pages, articles, chunks, records, log = [], [], [], [], []
    for n, (sid, published, title, slug, sentences, recs) in enumerate(ARTICLES, start=1):
        name, domain = names[sid]
        aid, cid = f"WEB{n:03d}", f"WEB{n:03d}_C01"
        candidate = f"D{published.replace('-', '')}-{n:03d}"
        url = f"https://{domain}/{published.replace('-', '/')}/{slug}/"
        text = " ".join(sentences)
        late = published < START
        seen = f"{max(published, START)}T14:{10 + n}:00+00:00"
        pages.append({"candidate_id": candidate, "source_id": sid, "source_name": name, "source_url": url, "final_url": url,
                      "canonical_url": url, "publication_date": published, "date_source": "article_metadata",
                      "checkpoint_status": "PASS"})
        articles.append({"daily_article_id": candidate, "source_name": name, "article_id": aid, "source": name,
                         "source_type": "Web_Article", "title": title, "source_url": url, "publication_date": published,
                         "retrieval_date": seen, "article_text": text, "http_status": 200, "content_type": "text/html; charset=UTF-8",
                         "title_extraction_method": "og:title", "source_extraction_method": "og:site_name",
                         "date_extraction_method": "checkpoint (article_metadata)", "body_extraction_method": "<article>",
                         "paragraph_count": len(sentences), "text_length": len(text), "warnings": "[]", "source_id": sid,
                         "run_id": RUN_ID, "candidate_id": candidate, "final_url": url, "canonical_url": url,
                         "canonical_url_method": "rel_canonical", "discovery_methods": "listing_link",
                         "publication_date_status": "IN_RANGE", "date_source": "article_metadata",
                         "scope_relevance": "DIRECT_COMPONENT_INTELLIGENCE", "cleaned_text": text, "original_length": len(text),
                         "cleaned_length": len(text), "characters_removed": 0, "boilerplate_lines_removed": 0,
                         "duplicate_lines_removed": 0, "cleaning_ratio": 0.0, "cleaning_warning": None,
                         "first_seen_utc": seen, "late": late})
        chunks.append({"run_id": RUN_ID, "chunk_id": cid, "article_id": aid, "source": name, "article_title": title,
                       "source_url": url, "publication_date": published, "chunk_number": 1, "chunk_text": text,
                       "chunk_length": len(text)})
        log.append({"batch_number": (n + 4) // 5, "article_id": aid, "chunk_id": cid, "llm_status": "SUCCESS",
                    "records_extracted": len(recs), "llm_attempts": 1, "model_name": "hand-written sample", "llm_error": None})
        for k, r in enumerate(recs, start=1):
            evidence = sentences[r["evidence"]] if isinstance(r["evidence"], int) else r["evidence"]
            records.append({
                "record_id": f"{cid}_R{k:02d}", "article_id": aid, "chunk_id": cid, "source": name, "article_title": title,
                "source_url": url, "publication_date": published, "raw_entity": r["entity"], "raw_signal": r["signal"],
                "raw_direction": r["direction"], "raw_driver": r["driver"], "evidence": evidence,
                "confidence": r["confidence"], "evidence_found": r["found"], "extraction_method": "LLM_OPENAI",
                "model_name": "hand-written sample", "extraction_timestamp": "2026-11-09T15:05:00+00:00", "run_id": RUN_ID,
                "schema_version": "03B-v7", "evidence_match_status": "EXACT_MATCH" if r["found"] else "NOT_FOUND",
                "timeframe": r["timeframe"], "magnitude_value": r["value"], "magnitude_unit": r["unit"],
                "reference_period": r["period"], "raw_suppliers": r["suppliers"], "raw_driver_class": r["driver_class"],
                "raw_lifecycle_status": r["lifecycle"], "raw_signal_role": r["role"], "raw_comparison_base": r["base"],
                "raw_magnitude_counted": r["counted"], "raw_magnitude_kind": r["kind"], "raw_magnitude_low": r["low"],
                "raw_magnitude_high": r["high"], "raw_magnitude_to": r["to"]})
    pd.DataFrame(pages).to_csv(RUN / "00I_public_access_and_date_filter_log.csv", index=False)
    pd.DataFrame(articles).to_csv(RUN / "01_web_articles_staging.csv", index=False)
    pd.DataFrame(chunks).to_csv(RUN / "02_web_chunks.csv", index=False)
    pd.DataFrame(records).to_csv(RUN / "03B_web_intelligence_raw_openai.csv", index=False)
    pd.DataFrame(log).to_csv(RUN / "03B_openai_processing_log.csv", index=False)
    usage = {"requests": len({row["batch_number"] for row in log}), "input_tokens": 20700, "cached_input_tokens": 13800,
             "output_tokens": 3300, "reasoning_tokens": 1900, "total_tokens": 24000}
    manifest = {
        "run_id": RUN_ID, "note": "Made-up sample week: invented sources, companies, articles and records.",
        "contract_version": "Data Contract v1.4", "pipeline_phase": "sample (made-up data, no LLM call)",
        "reporting_week": WEEK, "publication_start_date": START, "publication_end_date": END,
        "collection_last_run_date": "2026-11-09", "reporting_timezone": "America/Los_Angeles",
        "source_master_path": "Key Master/Source_Master_sample.xlsx",
        "keyword_master_path": "Key Master/Keyword_Master_sample.xlsx",
        "articles": len(articles), "late_articles": sum(a["late"] for a in articles), "chunks": len(chunks),
        "checkpoint_reviewer": "auto", "checkpoint_decision": "AUTO_APPROVED", "failed_checks": [], "warnings": [],
        "schema_versions": {"03B_web_intelligence_raw_openai.csv": "03B-v7"},
        # Made-up token figures, so the check that compares them with the request log (A3) has something to read.
        "token_usage_by_stage": [dict(usage, stage="llm_batch_extraction", model_name="hand-written sample", retries=0)],
        "token_usage_total": usage,
    }
    (RUN / "run_manifest_discovery.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return len(articles), len(records)


if __name__ == "__main__":
    MASTERS.mkdir(exist_ok=True)
    keyword_master()
    source_master()
    n_articles, n_records = sample_run()
    print(f"Sample masters in {MASTERS.name}/; sample run in {RUN.relative_to(REPO)}: {n_articles} articles, {n_records} records")
