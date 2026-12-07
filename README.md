# Supply-chain news intelligence pipeline

A scheduled pipeline that reads public electronics-industry news every day and, once a week, turns it into
**market events with a recommended purchasing action** for a buyer: buy early, negotiate, monitor, or no action.
Its weekly output is one Excel file that a Power BI report reads.

I built it as the web-news part of a university applied project for an industry sponsor's procurement team. The
daily collection ran on a schedule from 28 October 2026 and the weekly extraction from 9 November, until the
project was handed over in early December. This repository is the code as it ran, with the sponsor's name and
reference tables removed (see [What is not here](#what-is-not-here)).

![Web pipeline architecture](docs/architecture.png)

## What it does

| Stage | When | What happens | LLM |
|---|---|---|---|
| Daily collection | Every day, 06:00 | Finds new pages on the approved news sites, keeps public articles published that day or the day before that are about electronic components, saves their cleaned text | No |
| Weekly package | Monday, 07:00 | Takes the week's articles, removes broken records, cuts the articles into parts, runs the package checks | No |
| Extraction | Right after | A model reads every part and returns structured facts (price, lead time, availability, capacity, lifecycle), each with the sentence it comes from | Yes |
| Step 4 | Right after | Python rules map each fact to a product and category, merge facts into events, decide the action, check the result and build the weekly file | Small |
| Delivery | About 08:00 | The file is copied to the folder Power BI reads, and one summary email says whether anything needs a person | No |

## Results

- **Nine weekly files delivered.** The last four (reporting weeks 2026-W45 to W48) were built and delivered by the scheduler; the first five were built by hand while the rules were settled.
- **198 to 271 articles a week from 16 public news sites** (W44 to W48), giving 72 to 114 events a week across four component categories.
- **About US$0.40 to 0.52 a week** in model cost (1.2 to 1.6 million tokens). In W46, 81% of the input tokens were billed at the cached price. Details: [docs/cost.md](docs/cost.md).
- **0% to 0.8% of article parts without a result** per week; each such week names them in its summary email.

## Design decisions

- **The model extracts, the rules decide.** The model only returns facts with a quoted sentence. Category, supplier, event merging and the recommended action are plain Python rules ([Spec/step4/build_tables.py](Spec/step4/build_tables.py)), so the same input always gives the same action and every action names the rule that produced it (`action_rule_id`).
- **Every fact must be found in its article.** A record whose quote is not in the page text is kept for audit but never counted ([sample](sample_data/README.md): one record shows this).
- **A paid step is never retried by itself.** A failed extraction writes a marker, sends one alert and waits for a person, so a week is never paid twice by accident ([pipeline/newsintel/phase2.py](pipeline/newsintel/phase2.py)).
- **The scheduler is stateless.** One entry point, `run.py due`, is called every 30 minutes and decides from the clock and the `DONE` markers what is due, so a run missed while the computer slept is caught up ([pipeline/run.py](pipeline/run.py)).
- **Pages that give no answer are tried again with the dates of the day they failed.** Without this, an article published the day before a network error fell outside the next day's date window and was lost; I found the gap in the logs, recovered the lost pages and added a retry list with its own test ([pipeline/newsintel/daily.py](pipeline/newsintel/daily.py), [Spec/tests/test_retry_pages.py](Spec/tests/test_retry_pages.py)).
- **One source of rules.** The collection and extraction rules live in one notebook; the scheduled jobs execute its cells by marker instead of copying the code, so a rule changed in the notebook reaches the next run ([pipeline/newsintel/nbrunner.py](pipeline/newsintel/nbrunner.py)).
- **The output file is a fixed interface.** The weekly file's sheets and columns are checked before delivery, a file is never overwritten, and columns are only ever added ([Spec/validation/check_powerbi_file.py](Spec/validation/check_powerbi_file.py)).
- **Public pages only.** The crawler does not get around paywalls or bot checks; blocked sources are reported, not worked around.

## Try it on the sample data

The repository carries a made-up week (invented sources, companies and articles) and the tables the real code
builds from it. To build them again:

```bash
python3.12 -m venv .venv && .venv/bin/python -m pip install -r pipeline/requirements-lock.txt
```

```bash
.venv/bin/python sample_data/make_sample_data.py
```

```bash
.venv/bin/python Spec/step4/build_tables.py . sample_data/run sample_data/output
```

```bash
.venv/bin/python Spec/step4/build_review_workbook.py sample_data/output sample_data/output --week 2026-W45
```

The rule tests need no API key and no network:

```bash
.venv/bin/python Spec/tests/verify_2026-10-30_fixes.py offline
```

```bash
.venv/bin/python Spec/tests/test_retry_pages.py
```

What the sample shows, file by file: [sample_data/README.md](sample_data/README.md).

## Layout

| Path | Content |
|---|---|
| `pipeline/` | The scheduled jobs: `run.py` (entry point), `newsintel/` (daily, weekly, extraction and Step 4 runner, alerts, weekly summary), `config.toml` (settings template), scheduler scripts. Developer reference: [pipeline/README.md](pipeline/README.md) |
| `Web_Extraction_..._Website_Discovery.ipynb` | The notebook that holds the collection rules, the extraction schema and the prompt; its cells are what the jobs run |
| `Spec/step4/` | Facts to records, events, actions and weekly signals; event texts; the weekly workbook |
| `Spec/validation/` | Automatic checks of a week and of the Power BI file; the weekly review list |
| `Spec/tests/` | Rule regression test (31 checks), retry-list test, delivery-copy test |
| `Key Master/` | **Sample** Source Master and Keyword Master (made up) |
| `sample_data/` | A made-up week and its output |
| `docs/` | Architecture diagram, [runbook](docs/runbook.md), [cost](docs/cost.md) |

## What is not here

- **The project's Keyword Master and Source Master.** They belong to the project. `Key Master/` holds small made-up tables with the same sheets and columns, enough to run Step 4 and the tests.
- **Collected articles and weekly outputs.** The article text belongs to its publishers and the weekly files to the sponsor.
- **The Data Contract.** The code and documents cite its sections ("contract 5.3"); it is the project's specification and is not published. The rules it describes are the ones in `Spec/step4/`.
- **The other parts of the project** (a PDF pipeline, a forecast and the Power BI report), which teammates built.

Running the collection for real therefore needs your own list of public news sites (check each site's terms
first), your own vocabulary, and your own OpenAI API key.

## Known limits

- One computer runs everything; when it is off, nothing is collected and no email is sent.
- Record ids restart every week, so a model that combines several weekly files must join on the file and the id together.
- Tested on macOS only. Windows and Linux need their own scheduler entry.
- The pipeline records token use but has no spending limit of its own; set one in the API account.
