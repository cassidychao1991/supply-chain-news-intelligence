# Sample data

Everything in this folder and in `Key Master/` is **made up**: the news sources (on reserved `.example` domains),
the companies Northwind Memory, Halden Semiconductor, Kestrel Passives and Arroyo Circuits, the twelve articles and
every number. `make_sample_data.py` writes the inputs; the output is what the repository's own code builds from
them. No model was called: the extracted records were written by hand in the shape the model returns, and the
event summaries, which a model writes, are left empty.

## Input: `run/`

One reporting week (2026-W45, 2 to 8 November 2026) as the pipeline hands it to Step 4.

| File | Content |
|---|---|
| `00I_public_access_and_date_filter_log.csv` | One row per page checked: source, addresses, publication date, result |
| `01_web_articles_staging.csv` | The 12 articles with their cleaned text |
| `02_web_chunks.csv` | The article parts sent to the model (one per article here) |
| `03B_web_intelligence_raw_openai.csv` | 27 extracted records: product, signal, direction, size, period, suppliers, and the sentence each comes from |
| `03B_openai_processing_log.csv`, `run_manifest_discovery.json` | Request log and the run's manifest |

## Output: `output/`

| File | Content |
|---|---|
| `cumulative/record.csv`, `record_audit.csv` | Each record mapped to a product family, category and supplier, with why it is or is not counted |
| `cumulative/event.csv`, `event_record.csv`, `event_audit.csv` | 17 events, their member records, and the facts behind each action |
| `cumulative/weekly_category_signal.csv` and the other weekly tables | Each category's lean for the week |
| `checks/auto_checks.csv`, `checks/Review_List_2026-11-02.xlsx` | The automatic checks and the list a person reviews |
| `Step4_Review_2026-11-09.xlsx` | The weekly file a Power BI report reads |

## What the sample shows

| Case | Where | Result |
|---|---|---|
| A price rising now, reported by two sources, in a subcategory that also shows supply tightening | DRAM price (articles 1 and 2) | `PROCURE_EARLY`, rule R1 |
| Lead time lengthening now, two sources | Microcontrollers (articles 6 and 7) | `PROCURE_EARLY`, rule R1 |
| A price expected to rise, two sources | HBM (articles 2 and 3) | `NEGOTIATE`, rule R2 |
| A price rising now, two sources, no supply tightening | MLCC (articles 4 and 5) | `NEGOTIATE`, rule R2 |
| One source only, even with a stated size | Tantalum capacitors +5%, NAND Flash -4% | `MONITOR`, rule R5 |
| Nothing moving | MLCC lead time unchanged, PCB prices stable | `NO_ACTION`, rule R6 |
| Capacity upstream of what a buyer purchases | Foundry capacity (article 8) | `NO_ACTION`, rule U1, shown apart as upstream context |
| A range, a multiple and a from-to change | 18-22 weeks; lead times doubled; 20 weeks to 14 | `18-22 weeks`, `+100%`, `-6 weeks (to 14)` |
| A quote that is not in the article | `WEB006_C01_R02` | Not counted; warning B5 in `auto_checks.csv` |
| An old period and a passing remark | `WEB010_C01_R02`, `WEB010_C01_R03` | Not counted (historical, background) |
| A product the vocabulary does not list | `WEB011_C01_R01` (optical transceivers) | `Unmapped`, listed for vocabulary review |
| An article published the week before | Article 12 (30 October) | Dropped as late: it joins no event of the week |
