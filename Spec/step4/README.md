# Step 4: L1 record, L2 event, weekly signal (Data Contract v1.4, chapters 4-6)

Scripts that turn one pilot run's notebook outputs into the contract tables.

- `build_tables.py <project folder> <run folder> <output folder> [Keyword Master file]`: reads `03B`, `01`, `00I` and
  `run_manifest_discovery.json` from the run folder. Builds one reporting week (Monday-Sunday, Pacific time) at a time,
  as the weekly run will (contract 8.4): events are closed per week, late articles are merged or dropped, and the
  weekly signal continues the history. Writes:
  - `weekly/<YYYY-Www>/`: that week's `record`, `event`, `event_record`, `event_signal`, `weekly_category_signal`,
    `record_audit`, `event_audit`;
  - `cumulative/`: the same tables for every week built so far (Power BI reads these). Rows of the weeks the run
    covers are replaced, so rebuilding a week is safe; earlier weeks are kept;
  - `build_summary.json`.
- `build_review_workbook.py <output folder> <file.xlsx>`: one workbook from the cumulative tables (overview, weekly
  signal, actions by week and category, events, unmapped records grouped for Keyword Master review, all records).
  `build_review_workbook.py <output folder> <target folder> --week 2026-W43[,...|all]`: the weekly Power BI files
  (contract 7.1): one `Step4_Review_<week_start + 7 days>.xlsx` per reporting week from `weekly/<week>/`, holding only
  that week's rows (same sheets and columns); an existing file is skipped, never overwritten.
- `contract_rules.py`, `taxonomy.py`: rule modules copied on 2026-10-23 from
  `web_pipeline_output_colab/contract_v1/scripts/` and updated for v1.4 (Pacific time, "Lead Time").

Needs pandas, openpyxl, pydantic (use the scratchpad venv, not Anaconda).

Example (run 46acdb08):

    python Spec/step4/build_tables.py "$PWD" v6/web_pipeline_output v6/contract_tables
    python Spec/step4/build_review_workbook.py v6/contract_tables v6/Step4_Review_46acdb08.xlsx

## Rule changes after the first build (all recorded in Data Contract v1.4)

| Date | Change | Where |
| --- | --- | --- |
| 2026-10-23 | Keyword Master edition 2026-10-23 is the default (`Key Master/`); pass another file name as the fourth argument | `build_tables.py` |
| 2026-10-23 | Fallback terms also for Passives (general) and the keyword Storage solutions | `taxonomy.py` (`FALLBACK_SUBCATEGORIES`, `FALLBACK_FAMILIES`) |
| 2026-10-25 | Supplier from the evidence only when the Suppliers sheet lists it in the group of the record's category (rule 4.4 item 4) | `taxonomy.py` (`supplier`, `CATEGORY_SUPPLIER_GROUP`) |
| 2026-10-25 | Events: a candidate naming no supplier may join an event that names one (rule 5.1, on trial) | `build_tables.py` (clustering) |

| 2026-10-26 | `03B-v4` files: supplier, driver_class and lifecycle_status from the model's columns; rule values kept in `record_audit` (`rule_supplier`, `rule_driver_class`, `rule_lifecycle_status`) | `build_tables.py` |

| 2026-10-26 | Built week by week; events closed per week; late articles (published before the run's first week) kept only when merged, else `LATE_DROPPED`; older than 7 days `LATE_TOO_OLD`; published after the last week `WAITS_FOR_NEXT_RUN`; weekly folders + cumulative tables | `build_tables.py` |
| 2026-10-26 | `03B-v4` `raw_suppliers` is a list; records carry `suppliers` (all) and `supplier` (the first); events merge when the two sides share any supplier | `build_tables.py` |

| 2026-10-29 | Rule 4.3 Historical: `reference_period` read as dates (`contract_rules.period_range`); a period that ended more than 45 days before publication makes the record `Historical` and not countable; Current with a later period becomes Forward. Records gain `period_start`, `period_end`; `record_audit.timeframe_decided_by` | `contract_rules.py`, `build_tables.py` |
| 2026-10-29 | R1 reads its own signal's timeframe (`event_signal.timeframe`), no longer "any member Current"; `action_basis.happening_now` follows | `build_tables.py` |

| 2026-10-29 | Rule 4.7: one countable record per article for the same evidence, signal type, effect and product family; copies get `not_counted_because` = Duplicate record and `record_audit.duplicate_of`; the kept record takes the copies' suppliers and a missing size | `build_tables.py` |

| 2026-10-29 | Fact-level events (rule 5.1): one claim = category, product family, signal type, effect, Current/Forward; events gain `signal_type`, `family_summary_id`. New tables `product_family_summary` (sheet `Product_Family_Summary`) and `weekly_subcategory_signal`. `weekly_category_signal` counts product families by their vote now, plus outlook columns. Corroboration route reads the subcategory's lean (own week included) | `build_tables.py`, `build_review_workbook.py`, `write_event_text.py`, `build_blind_review.py` |

| 2026-10-29 | Coverage (section 6.5): new table `weekly_coverage` (sheet `Weekly_Coverage`): collection mode (scheduled / backfill), articles and sources behind each week's claims, top source and its shares, source-concentration warning (> 40%, at least 5 records); the same per category added to `weekly_category_signal`. Display only | `build_tables.py`, `build_review_workbook.py` |

| 2026-10-29 | `03B-v5` files: `raw_signal_role` (only `reported` counts; `historical` is also Historical; `background` gets `not_counted_because` = Background remark), `raw_comparison_base`, `raw_magnitude_counted` (magnitude text "50,000 wafers per month"); records gain `signal_role`, `comparison_base`, `magnitude_counted`. Default Keyword Master edition 2026-10-29 (memory substrate(s) → IC substrates) | `build_tables.py`, `write_event_text.py` |

| 2026-10-30 | `magnitude_text` carries a sign for a change (`+5%`, `-33%`, `+5 fabs a year`), none for a level (`52 weeks`): `03B-v6` `raw_magnitude_kind`, else percent or a comparison base = change. `03B-v6` files read; records gain `magnitude_kind` | `build_tables.py` |

| 2026-10-31 | Rule 4.2 Lead Time relabel removed (it kept the direction, so Availability Decreasing became Lead Time Decreasing, easing); `signal_type()` only spells "LeadTime" as "Lead Time". Rebuilt: `v7/contract_tables_reextract_03B-v6`, `v7/contract_tables_reextract_03B-v5_rebuilt`, `v7/contract_tables_v4_rebuilt` | `contract_rules.py` |

| 2026-11-01 | Claims no longer split by supplier (rule 5.1; `suppliers` lists all named). Duplicate records: within a chunk, different components kept; a copy is the same evidence in another chunk (rule 4.7). `03B-v7` read: unit `times` written `12.5x`; `raw_magnitude_low`/`raw_magnitude_high` give `14-18 weeks`; records gain `magnitude_low`, `magnitude_high` | `build_tables.py`, `write_event_text.py` |

| 2026-11-01 | Rule 4.4 item 5: a generic fab term with memory-only suppliers maps to Memory chips (`record_audit.family_remapped`). `03B-v7` `raw_magnitude_to` (rule 34): `magnitude_text` adds the level reached, `-$13-18 (to $30)`; records gain `magnitude_to` | `build_tables.py` |
| 2026-11-01 | Prompt rule 35 (same-time comparison is not a change) and the HBM/conventional DRAM direction example (notebook Cell 14); no Step 4 code change | — |
| 2026-11-02 | Rule 4.4 item 5 extended: a generic wafer term (wafers, wafer, silicon wafer, 300mm wafer) with memory-only suppliers maps to Memory chips when the evidence says fab (`v10/`: Micron's ID1/ID2/New York fabs written "Semiconductor wafer") | `build_tables.py` |
| 2026-11-02 | Review workbook / Power BI file: `member_record_ids` appended to the Events sheet (it was in `event.csv` already; contract 7.1) | `build_review_workbook.py` |
| 2026-11-02 | Weekly output: `build_review_workbook.py --week` writes one Power BI file per reporting week, only that week's rows (user decision 2026-11-02); the cumulative workbook is unchanged. Backfill W40-W43 written to `v10/weekly_output/` (`Step4_Review_2026-10-05` to `2026-10-26`); `v10/Step4_Review_2026-10-26.xlsx` (all four weeks) left as it was | `build_review_workbook.py` |
| 2026-11-03 | A Lead Time size given as a multiple is written as the percent change it states (2x -> +100%, `percent`, change); the model's values in `record_audit.magnitude_converted` (contract 3.5; PCB "lead times have doubled", 2026-W44) | `build_tables.py` |
| 2026-11-01 | The level reached of a from-to change is written with thousands separators: `+20,000 square meters per month (to 40,000)` | `build_tables.py` |

| 2026-11-01 | Keyword Master edition 2026-11-01 is the default (notebook Cell 4 reads the same edition); its `Affects Category` column K is not read (contract 8.2, item 17 open). New event and product-family columns, added last: `lead_time_table_subcategory` (Component_Taxonomy column C, by product family, as written; null when unlisted; `taxonomy.lead_time_table_subcategory`) and `display_page` (Upstream context when the subcategory is in `UPSTREAM_SUBCATEGORIES` = {Foundry & Advanced Packaging}, else Category; a constant, no Keyword Master column). Rule U1 before R1-R6: Upstream context events get NO_ACTION, `action_rule_id` U1, no stance (asserted). `weekly_category_signal` and `weekly_subcategory_signal` count Category families only; `product_family_summary` keeps the upstream rows. Ranking within (display_page, category); `is_top_event` only for Category events. LLM text: upstream events get `event_summary` and `action_reason` (U1 reason: upstream background, no purchasing action, no rule code); payloads carry `upstream_context`; `category_summary` keeps them in its input, marked, while the direction follows the counts. Review workbook: `display_page`, `lead_time_table_subcategory` appended to Events and Product_Family_Summary; no Upstream_Watch sheet. Rebuilt into `v7/contract_tables_reextract_03B-v6_upstream/` (comparison `v7/Step4_upstream_comparison_2026-11-01.xlsx` / `.md`; LLM stage dry run only). No Power BI `Step4_Review_YYYY-MM-DD.xlsx` written: the 7.1 meaning changes await the project owner's approval | `taxonomy.py`, `build_tables.py`, `write_event_text.py`, `build_review_workbook.py` |
| 2026-11-01 | Review workbook / Power BI file: `signal_strength` appended to the Events sheet (it was in `event.csv` already; contract 7.1) | `build_review_workbook.py` |
| 2026-11-01 | Project owner approved the three upstream meaning changes (`Weekly_Signal` leaves out Upstream context events; U1 `NO_ACTION`; ranking within `display_page`, no Upstream context top events). Recorded in contract 6.2, 7.1 and 8.2 item 17(b); no code change | — |
| 2026-11-10 | Section 5.3: the stated-size route to R2/R3 is removed; `NEGOTIATE` needs two sources or the subcategory's trend. `action_basis` keeps the two `stated_size_*` fields for information; the Stage 7 prompt no longer lists a stated size as a condition | `build_tables.py` (`apply_actions`), `write_event_text.py` |
| 2026-11-10 | Section 5.3, R1 price route: a price rising now (Current) gives `PROCURE_EARLY` when the same subcategory has a current Lead Time or Availability tightening claim in the week; otherwise, and for an expected rise, R2. `action_basis` gains `price_rising_now`, `supply_tightening_now_in_subcategory`. Checked by AC1-AC7 (`Spec/tests/verify_2026-10-30_fixes.py offline`) | `build_tables.py` (`apply_actions`), `write_event_text.py` |
| 2026-11-14 | No Step 4 code change. Contract 5.1 now states that an event's articles can come from two calendar weeks (late articles, 8.4), and 8.4 names the five values of rule 5.1; the checks that join events to records use `reporting_week` (`Spec/validation/`) | — |
| 2026-11-30 | No Step 4 code change. Data Contract restructured: sections 1 to 8 state the rule in force, the history moved word for word to the new Appendix F; added terms (1.5), the audit and bridge tables `record_audit`, `event_audit` and `event_record` (6.6) and an index of every column (Appendix G); Appendix A now mirrors the models validated in `build_tables.py`. Stated in 5.3 and 6.2: a scheduled weekly build holds its own week only, so the subcategory-trend route is not met there and `streak_weeks` is 1 | — |

Run 9c18b52b rebuilt with the 2026-10-29 rules: `v7/contract_tables_2026-10-29/` (Historical, R1 timing; before/after in `v7/Point4_timeframe_change_2026-10-29.xlsx`), then `v7/contract_tables_2026-10-29_dedup/` (plus duplicate records; `v7/Step1_duplicate_records_2026-10-29.xlsx`), then `v7/contract_tables_2026-10-29_facts/` (plus fact-level events; `v7/Step2_fact_level_events_2026-10-29.xlsx`, review workbook `v7/Step4_Review_9c18b52b_fact_events_2026-10-29.xlsx`).

Run 46acdb08 with these rules: 563 records, 393 countable, 68 events over four weeks (55 when all weeks were clustered together).

## LLM text (Stages 6 and 7)

`write_event_text.py <output folder> [--weeks 2026-W41,...] [--dry-run] [--model NAME]` runs after `build_tables.py`.
It fills `event_title` (merged events), `event_summary` and `action_reason`, and writes `category_summary.csv`
(one row per category per reporting week), in the weekly folders and the cumulative tables. Every text is checked
(length, numbers not in the input) into `llm_text_checks.csv`; requests go to `llm_text_usage_log.csv`.
The OpenAI key comes from the `OPENAI_API_KEY` environment variable only. `--dry-run` writes the prompts to
`llm_text_prompts/` and estimates tokens without calling the API. Rebuilding a week with `build_tables.py` clears its
text, so run this script again afterwards. Needs `openai` and `tiktoken` as well.

## Blind review of actions

`build_blind_review.py <tables folder> <output folder> EVT-... (10 event_ids)` writes a review workbook for a buyer
(facts, summary, evidence and links; no action or reason; answer columns with drop-downs; cases shuffled) and an
internal answer key. `build_blind_review.py --compare <key.xlsx> <returned review.xlsx> <out.xlsx>` compares the
buyer's choices with the system's. First used on 2026-10-27 for the client's buyer, 10 events of run 9c18b52b (`buyer_review/`).

Run 4f82b97d (v8, 2026-10-30; first 03B-v5 run, a re-crawl of 2026-09-28 to 2026-10-25 with 86 articles, not comparable
with v7 week by week): `v8/contract_tables/`, review workbook `v8/Step4_Review_4f82b97d.xlsx`. 512 records, 263 countable
(Background remark 38, Historical period 16), 157 events; event texts not yet written.
