# Cost (OpenAI usage)

As of 2026-11-30. The only paid service is the OpenAI API, used once a week for the extraction and the event
texts. The daily collection and the weekly package call no paid service.

## Summary

- **About 1.2 to 1.6 million tokens a week, about US$0.40 to 0.52 a week, about US$2 a month.**
- The pipeline has no token or cost limit of its own. A monthly spend limit in the API account, for example
  US$10, leaves room for a rerun or a busy news week.

## Per week

| Reporting week | News of | Articles | Article parts sent | Extraction tokens | Event-text tokens | Total tokens | Estimated cost |
|---|---|---|---|---|---|---|---|
| 2026-W44 | Oct 26 - Nov 1 | 198 | 665 | 1,133,910 | about 90,000 | about 1,224,000 | about US$0.40 |
| 2026-W45 | Nov 2 - Nov 8 | 236 | 737 | 1,264,415 | 100,612 | 1,365,027 | about US$0.45 |
| 2026-W46 | Nov 9 - Nov 15 | 271 | 907 | 1,467,464 | 69,335 | 1,536,799 | about US$0.51 |
| 2026-W47 | Nov 16 - Nov 22 | 262 | 925 | 1,497,167 | 84,756 | 1,581,923 | about US$0.52 |
| 2026-W48 | Nov 23 - Nov 29 | 239 | 842 | 1,413,191 | 106,764 | 1,519,955 | about US$0.50 |

- W44's extraction ran by hand before the scheduled pipeline; its event-text figure is from a later rebuild. In W45
  Step 4 was run a second time after a rule change; the table shows one run, as in a normal week.
- In W46, 81% of the input tokens were cached (1,026,116 of 1,266,736): the instructions repeated in every request
  are billed at the lower cached price.
- Every week's figures are recorded in `pipeline_data/state/llm_run_log.csv` and `step4_run_log.csv`, and the weekly
  summary email shows them.

## How the cost is estimated

The price per token comes from the usage page of the project's API account: US$6.22 for 18,820,373 tokens from
2026-08-24 to 2026-11-21, about **US$0.33 per million tokens** with input, cached input and output together. That
period also holds development and test runs, whose share of cached input (64.7%) is lower than in a scheduled week,
so the weekly cost is, if anything, a little lower than estimated here. Another account's price will differ: put
your own blended price into `[phase2] usd_per_million_tokens` in `pipeline/config.toml`.

## What drives the cost

- **The number of articles.** Each article costs about 5,700 to 6,400 tokens. A week of about 400 articles would
  cost about 2.3 million tokens, about US$0.75.
- **Very long articles are skipped.** An article longer than 20 parts is not sent to the model (at most one a week
  so far), which keeps a single long page from costing as much as a dozen news items.
- **A failed step is not retried by itself**, so a week is never paid twice by accident. Running a week again by
  hand pays its extraction again; running only Step 4 again costs about 5% of a week.
