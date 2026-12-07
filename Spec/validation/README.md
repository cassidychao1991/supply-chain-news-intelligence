# Output validation (Data Contract v1.4, section 8.6)

Run after Step 4 (`Spec/step4/build_tables.py`), with the pipeline environment (`~/.newsintel_venv/bin/python`).
None of these scripts changes a table.

| Level | Script | Output |
| --- | --- | --- |
| 1 automatic | `check_values.py <run folder> <Step 4 folder> [--no-regression]` | `<Step 4 folder>/checks/auto_checks.csv`; exit 1 on a FAIL |
| 1 automatic | `check_powerbi_file.py <Step4_Review_YYYY-MM-DD.xlsx> [--target-dir DIR]` | printed; exit 1 on a FAIL |
| 2 and 3 | `build_review_list.py <run folder> <Step 4 folder> [--week YYYY-MM-DD] [--out FILE]` | `<Step 4 folder>/checks/Review_List_<week>.xlsx`: Summary, Flagged, Drift, Top_Events, Sample_Records |

Example (the `03B-v7` re-extraction):

    python Spec/validation/check_values.py v9 v9/contract_tables
    python Spec/step4/build_review_workbook.py v9/contract_tables Step4_Review_2026-10-19.xlsx
    python Spec/validation/check_powerbi_file.py Step4_Review_2026-10-19.xlsx
    python Spec/validation/build_review_list.py v9 v9/contract_tables --week 2026-10-19

| Date | Change |
| --- | --- |
| 2026-11-01 | First version: checks A1–A3, B1–B5, C1–C7, D1, I1–I6; flags F1–F7 and drift; top events and record sample |
| 2026-11-02 | F6 also reads the records' `reference_period` (the event-text prompt passes it on; "2027" was a false hit on `v10/`) |
| 2026-11-03 | A3 compares the batch-extraction stage (a weekly manifest also counts one API test request). B2 checks `record_id` within its week and reports ids reused across weeks; B3 and the review list join records within the event's week (ids repeat across runs, contract 8.2 item 19) |
| 2026-11-09 | D1 (rule regression) is skipped by the scheduled weekly run (`--no-regression`) and run by hand after a rule change; `Spec/tests/verify_2026-10-30_fixes.py offline` no longer reads run v7 (cases written in the test; F1 runs the current Step 4 on a made-up run) |
| 2026-11-14 | B2, B3 and the review list (members, the week's records, drift) read the record's `reporting_week` instead of its `week_start`: a late article keeps the `week_start` of its publication date but belongs to its event's week (contract 5.1, 8.4), so B3 failed on its records and the review list raised false flags. Tested on a copy of 2026-W45 with one article made late: B3 FAIL (7 records) before, PASS after; no change on the tables as they are. Earlier versions in `backup/` |
