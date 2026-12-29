# Evaluation report -- research-N2IU.SI-2026-12-18_161436

_Run 2026-12-18 16:45 · LangSmith project `sgx-workflow-v2` · judge gpt-5.6-luna · faithfulness minimum 0.95 (every answer)_

## Summary

```
{
  "units_collected": 348,
  "failures": 36,
  "not_scored": 0,
  "by_category": {
    "v3.page/ocr_dropped": 10,
    "v3.page/unsupported_claim": 9,
    "v3.image/chart_misread": 5,
    "summary.answer/wrong_citation": 4,
    "v3.page/ocr_misread": 3,
    "v3.page/ocr_garbled": 2,
    "analyst.call/wrong_citation": 2,
    "summary.answer/off_topic": 1
  },
  "labelled_in_langsmith": 36,
  "queued_for_review": {
    "v3.image": 5,
    "v3.page": 24,
    "summary.answer": 5,
    "analyst.call": 2
  },
  "spot_checks_queued": {
    "summary.answer": 5,
    "analyst.call": 2,
    "v3.page": 5,
    "v3.image": 5
  },
  "dev_tests_added_from_your_reviews": {
    "analyst.call": 1,
    "summary.answer": 1,
    "v3.page": 4
  },
  "regression_tests_added_from_passing_runs": {
    "summary.answer": 2,
    "analyst.call": 2,
    "v3.page": 2,
    "v3.image": 2
  },
  "awaiting_your_review": {
    "v3.image": 10,
    "v3.page": 29,
    "summary.answer": 10,
    "analyst.call": 4
  },
  "regression": {
    "summary.answer": "PASS",
    "analyst.call": "PASS",
    "v3.page": "PASS",
    "v3.image": "PASS"
  },
  "sets": {
    "summary.answer": "dev 16, regression 12",
    "analyst.call": "dev 10, regression 10",
    "v3.page": "dev 66, regression 12",
    "v3.image": "dev 3, regression 12"
  },
  "metrics_trusted_to_gate": [],
  "kappa": {
    "analyst.call": 0.85,
    "summary.answer": 0.63,
    "v3.page": 0.39,
    "v3.image": 0.8,
    "search.stock": null
  },
  "metric_kappa": {
    "v3.page \u00b7 judge.faithfulness": 0.45,
    "v3.image \u00b7 judge.image_faithfulness": 0.29,
    "summary.answer \u00b7 judge.faithfulness": null,
    "summary.answer \u00b7 judge.answer_relevancy": 0.85,
    "summary.answer \u00b7 judge.citation_accuracy": 0.68,
    "analyst.call \u00b7 judge.faithfulness": null,
    "analyst.call \u00b7 judge.citation_accuracy": 0.82
  },
  "slices_trusted_to_gate": [],
  "unit_tests": {
    "search.rules": "44/44 passed"
  },
  "token_costs": "orchestrator/data/token_costs.xlsx (sheet Evaluation, Run ID eval-...)"
}
```

## Find it in LangSmith

Datasets and the review queues belong to the workspace, not the tracing project, so open them from these links (or the left sidebar's **Datasets & Experiments** / **Annotation Queues**), not from the project's own tabs.

- Traces: sgx-workflow-v2 -- filter by metadata `workflow_run_id` = `research-N2IU.SI-2026-12-18_161436`
- Judge runs (the claims, facts and verdicts behind each judge score, with tokens and cost): tag `eval-judge` in the same project, or click a `judge.*` score's source on a run
- Dev and regression tests for summary.answer: sgx-workflow-v2-summary.answer (splits `dev` and `regression`; Experiments tab: the checks)
- Dev and regression tests for analyst.call: sgx-workflow-v2-analyst.call (splits `dev` and `regression`; Experiments tab: the checks)
- Dev and regression tests for v3.page: sgx-workflow-v2-v3.page (splits `dev` and `regression`; Experiments tab: the checks)
- Dev and regression tests for v3.image: sgx-workflow-v2-v3.image (splits `dev` and `regression`; Experiments tab: the checks)
- Failures of search.stock to review: sgx-workflow-v2-review-search.stock
- Failures of v3.image to review: sgx-workflow-v2-review-v3.image
- Failures of v3.page to review: sgx-workflow-v2-review-v3.page
- Failures of summary.answer to review: sgx-workflow-v2-review-summary.answer
- Failures of analyst.call to review: sgx-workflow-v2-review-analyst.call

## Scores by unit

Passed is out of the records that could be scored: a record whose main judge should have run and didn't (timeout, crash, over the image limit) is **not scored**, neither passed nor failed.

| Unit | Records | Passed (of scored) | Not scored | Metric means |
|---|---|---|---|---|
| analyst.call | 4 | 2 of 4 (50%) | 0 | assessments_valid 1.00, citation_coverage 1.00, complete 1.00, findings_cited 1.00, findings_pages_resolve 1.00 (3/4 scored), no_error 1.00, citation_accuracy 0.62, consistency 0.80, faithfulness 1.00 |
| summary.answer | 11 | 6 of 11 (55%) | 0 | citation_coverage 1.00, citations_present 1.00, citations_resolve 1.00, no_error 1.00, answer_relevancy 0.91, citation_accuracy 0.93, faithfulness 1.00 |
| v3.image | 138 | 133 of 138 (96%) | 0 | no_error 1.00, image_faithfulness 0.96 (44/138 scored) |
| v3.page | 195 | 171 of 195 (88%) | 0 | input_garbled 0.99 (194/195 scored), no_error 1.00, no_vacuous 1.00, numbers_on_page 1.00, ocr_coverage 0.99 (192/195 scored), ocr_line_order 0.99 (157/195 scored), ocr_number_coverage 0.99 (44/100 scored), ocr_numbers 1.00 (177/195 scored), ocr_table_number_coverage 0.98 (94/95 scored), ocr_words 0.99 (192/195 scored), page_matches_pdf 1.00 (194/195 scored), faithfulness 0.99 |

### Not scored

Records a check couldn't score (no score is not a pass). In LangSmith: filter the project by feedback `<metric>` = `not_scored`; the comment is the reason.

- analyst.call · `code.findings_pages_resolve`: 1 of 4 -- 1 no page references in the output
- v3.image · `judge.image_faithfulness`: 94 of 138 -- 94 not judged: decorative image
- v3.page · `code.input_garbled`: 1 of 195 -- 1 too little text to tell
- v3.page · `code.ocr_coverage`: 3 of 195 -- 2 brand page; 1 text layer garbled
- v3.page · `code.ocr_line_order`: 38 of 195 -- 38 fewer than 5 OCR lines match the text layer
- v3.page · `code.ocr_number_coverage`: 56 of 100 -- 56 fewer than 5 numbers in the text layer
- v3.page · `code.ocr_numbers`: 18 of 195 -- 18 no numbers on the page
- v3.page · `code.ocr_table_number_coverage`: 1 of 95 -- 1 fewer than 5 numbers in the text layer
- v3.page · `code.ocr_words`: 3 of 195 -- 2 brand page; 1 text layer garbled
- v3.page · `code.page_matches_pdf`: 1 of 195 -- 1 too little text outside chart descriptions to compare

## Failures by category

### v3.page · ocr_dropped (10)

- **numeric_ocr_loss** (6): OCR misses numeric values, especially numbers in tables or dense numeric content, despite their presence in the PDF text layer. _Fix to try: Use higher-resolution or table-aware OCR preprocessing, and validate OCR output against the PDF text layer with targeted numeric re-recognition._
- **header_text_ocr_exclusion** (4): OCR omits recurring running headers, section tabs, and nearby financial-note text while otherwise retaining most page content. _Fix to try: Include page margins and header regions in OCR, or explicitly merge detected running-header text from the PDF text layer into the OCR output._
- In LangSmith: filter `sgx-workflow-v2` by feedback `eval.pattern` = a name above (or `eval.category` = `ocr_dropped`) and metadata `workflow_run_id` = `research-N2IU.SI-2026-12-18_161436`
- Example: N2IU.SI - Mapletree Pan Asia Commercial Trust_2025_AR.pdf · page 163 (run `01a28847-9926-71b2-9413-8e56755b13f9`)
  - code.ocr_table_number_coverage: 9 of 64 text-layer numbers not in the OCR: 200000 x2, 175000, 100000, 250000, 112500, 19333, 150000, 1094333
- Example: N2IU.SI - Mapletree Pan Asia Commercial Trust_2025_AR.pdf · page 157 (run `01a28847-4213-73f2-833d-949bae754f0f`)
  - code.ocr_table_number_coverage: 9 of 55 text-layer numbers not in the OCR: 136 x2, 2025, 000, 396, 488, 446, 323, 36878821

### v3.page · unsupported_claim (9)

- **entity_role_and_sequence_misattribution** (5): The output confuses entities, locations, organizational responsibilities, titles, or the chronological order of biographical events. _Fix to try: Use structured extraction with explicit subject-role-location-time fields and verify each attribution against the source before composing the answer._
- **quantitative_detail_and_calculation_errors** (4): The output omits material figures or misreads, aggregates, scales, or calculates numerical information from the source. _Fix to try: Preserve all source-provided figures in intermediate data, label units and aggregation scope, and independently check calculations and percentage changes before finalizing._
- In LangSmith: filter `sgx-workflow-v2` by feedback `eval.pattern` = a name above (or `eval.category` = `unsupported_claim`) and metadata `workflow_run_id` = `research-N2IU.SI-2026-12-18_161436`
- Example: N2IU.SI - Mapletree Pan Asia Commercial Trust_2025_AR.pdf · page 158 (run `01a28847-52fe-7023-9696-163c39a3e7da`)
  - judge.faithfulness: The score is 0.93 because the actual output reverses HK Gateway Plaza Company Limited’s locations, stating it is incorporated in Hong Kong and operates in China, whereas the context says it is incorporated in China and conducts business in Hong Kong.
- Example: N2IU.SI - Mapletree Pan Asia Commercial Trust_2025_AR.pdf · page 94 (run `01a28844-97c7-7353-bc47-b51c8d4285f9`)
  - judge.faithfulness: The score is 0.94 because the output incorrectly attributes risk appetite approval to the AC instead of the Board and assigns stress tests and scenario analysis to the Sponsor’s RM department instead of the Manager, though the remaining information is largely faithful.

### v3.image · chart_misread (5)

- **missing_chart_labels** (3): The agent infers periods, metrics, financial context, or currency units that are not visibly labeled in the chart. _Fix to try: Prompt the agent to report only labels and units that are explicitly visible, and mark unlabeled elements as unknown._
- **unsupported_text_expansion** (2): The agent expands abbreviations or adds qualifiers that do not appear in the image. _Fix to try: Require exact transcription of visible text and prohibit abbreviation expansion or parenthetical additions unless they are shown in the image._
- In LangSmith: filter `sgx-workflow-v2` by feedback `eval.pattern` = a name above (or `eval.category` = `chart_misread`) and metadata `workflow_run_id` = `research-N2IU.SI-2026-12-18_161436`
- Example: Mapletree Pan Asia Commercial Trust - Mapletree Pan Asia Commercial Trust_2025_AR.pdf · page 60 · image imgs/img_in_chart_box_60 (run `01a2883d-bd80-73b2-a5f3-34d3d94d5ed8`)
  - judge.image_faithfulness: FY24/25 top segment is Q4. -- not visible: The segment has no visible quarter label.; FY24/25 upper-middle segment is Q3. -- not visible: The segment has no visible quarter label.; FY24/25 lower-middle segment is Q2. -- not visible: The segment has no visible quarter label.; FY24/25 bottom segment is Q1. -- not visible: The segment has no visible quarter label.; FY25/26 t
- Example: Mapletree Pan Asia Commercial Trust - Mapletree Pan Asia Commercial Trust_2025_AR.pdf · page 43 · image imgs/img_in_image_box_60 (run `01a2883b-9e1f-7bf1-9c9e-606c970b24fa`)
  - judge.image_faithfulness: GRI means “Gross Rental Income.” -- not visible: The image shows the abbreviation “GRI” but does not spell it out.; WALE means “Weighted Average Lease Expiry.” -- not visible: The image shows “WALE” but does not spell it out.; Portfolio (Total): 2.4 years. -- not visible: The image shows “Portfolio” and 2.4, but does not include the label “(Total).”

### summary.answer · wrong_citation (4)

- **citation_scope_mismatch** (4): Claims extend beyond what the cited source explicitly supports or rely on relevant information from uncited pages. _Fix to try: Verify each claim against the cited passage and either narrow the wording to the source or add citations for the pages that directly support it._
- In LangSmith: filter `sgx-workflow-v2` by feedback `eval.pattern` = a name above (or `eval.category` = `wrong_citation`) and metadata `workflow_run_id` = `research-N2IU.SI-2026-12-18_161436`
- Example: N2IU.SI · What are the key risks (eg. market, credit, liquidity, operational) faced by the (run `01a2884b-3c6f-7453-9cee-ebefbafafa71`)
  - judge.citation_accuracy: claim 6: The source assigns creditworthiness monitoring to the asset management team, while the Credit Control Committee reviews debtor balances and portfolio arrears; it does not say the committee monitors creditworthiness. (no other page given states it)
- Example: N2IU.SI · What (products/services/customer profile/geographical segments) are the largest  (run `01a2884b-2d0e-70e0-ab87-cdf6ae4a00c6`)
  - judge.citation_accuracy: claim 3: The text states the combined 56% gross revenue and 57% NPI contributions, but does not explicitly establish that VivoCity and MBC are the largest asset contributors. (stated on uncited Mapletree Pan Asia Commercial Trust_2025_AR.pdf, p. 42)

### v3.page · ocr_misread (3)

- **table_numeric_ocr_loss** (2): OCR fails to capture or accurately align a substantial number of numeric values in dense financial tables. _Fix to try: Use table-aware OCR with numeric validation and compare extracted values against the PDF text layer using normalized number matching._
- **text_layer_ocr_mismatch** (1): OCR detects words or numbers that are absent from, or inconsistently represented in, the PDF text layer. _Fix to try: Improve page-level OCR/text-layer alignment and filter low-confidence or duplicated OCR tokens before comparison._
- In LangSmith: filter `sgx-workflow-v2` by feedback `eval.pattern` = a name above (or `eval.category` = `ocr_misread`) and metadata `workflow_run_id` = `research-N2IU.SI-2026-12-18_161436`
- Example: N2IU.SI - Mapletree Pan Asia Commercial Trust_2025_AR.pdf · page 200 (run `01a28849-b150-7e23-953a-b396cd617281`)
  - code.ocr_numbers: 1 of 5 OCR numbers not in the text layer, e.g. ['004791'] | code.ocr_words: 15 of 45 OCR words not in the text layer (or more often than there): asia 2 of 4, commercial 2 of 4, mapletree 3 of 5, annual 1 of 2, footnotes 0 of 1, forestry 0 of 1
- Example: N2IU.SI - Mapletree Pan Asia Commercial Trust_2025_AR.pdf · page 166 (run `01a28847-c7a6-7552-b8cf-d4ff5cdaaf8f`)
  - code.ocr_numbers: 4 of 27 OCR numbers not in the text layer, e.g. ['12057', '12331', '14527', '14811'] | code.ocr_table_number_coverage: 4 of 37 text-layer numbers not in the OCR: 1.2331, 1.4527, 1.2057, 1.4811

### v3.page · ocr_garbled (2)

- Example: N2IU.SI - Mapletree Pan Asia Commercial Trust_2025_AR.pdf · page 120 (run `01a28845-2423-7e91-83f0-767fb549410c`)
  - code.ocr_words: 8 of 97 OCR words not in the text layer (or more often than there): quot 0 of 8
- Example: N2IU.SI - Mapletree Pan Asia Commercial Trust_2025_AR.pdf · page 49 (run `01a28842-4e52-7323-be8b-914b84cd2039`)
  - code.ocr_words: 6 of 62 OCR words not in the text layer (or more often than there): quot 0 of 6

### analyst.call · wrong_citation (2)

- Example: N2IU.SI · management (run `01a2884b-b035-74b3-8dbd-38304c07f0d4`)
  - judge.citation_accuracy: claim 6: The cited text identifies PTB, VB, and LTI awards linked to TSR, but does not state that the LTI awards are equity-linked.; claim 10: The cited text supports a significant variable performance-linked component and claw-back provisions, but does not state that the component is equity-linked.
- Example: N2IU.SI · quant (run `01a2884b-7b5b-7a51-95e6-be3033b8f84b`)
  - judge.citation_accuracy: claim 1: The cited text supports overseas operating challenges and transformation pressures, but does not state a FY2026 drop.; claim 2: The evidence supports overseas-market headwinds, but does not state a FY2026 decline or lower net profitability.; claim 3: The cited text describes asset-enhancement initiatives, but does not establish the absence of an outlier, consisten

### summary.answer · off_topic (1)

- Example: N2IU.SI · Who are the key members of management? (run `01a2884b-0aa8-72a2-9712-b337a3114486`)
  - judge.answer_relevancy: The score is 0.20 because the response largely lists board directors and their roles rather than identifying the company’s key management members. It receives limited credit only if some listed individuals overlap with management, but it does not directly answer the question.

## Your review, dev tests and regression tests

Failures and a few passing spot checks go to your review queues. Score a run `human` = 0 (not acceptable) to make it a dev test, 1 if it's fine; in the Reviewer Note say which check was wrong. Passing runs are added to the regression sets.

- Failures queued for your review in LangSmith (one queue per unit, `sgx-workflow-v2-review-<unit>`): v3.image 5, v3.page 24, summary.answer 5, analyst.call 2
- Passing runs queued as spot checks (score them too; a 0 is a failure the judge missed): summary.answer 5, analyst.call 2, v3.page 5, v3.image 5
- New dev tests from your reviews (scored `human` = 0): analyst.call 1, summary.answer 1, v3.page 4
- Awaiting your review (in the queues, no `human` score yet): v3.image 10, v3.page 29, summary.answer 10, analyst.call 4
- Passing runs added to the regression sets: summary.answer 2, analyst.call 2, v3.page 2, v3.image 2

### The dev and regression sets

Dev: failures you confirmed; run by hand while you change an agent (`python -m evals.regress --unit <unit> --set dev --version <name>`), its pass rate should rise. Regression: cases that pass; checked below after every weekly run, every test should pass.

| Unit | Dev tests | Regression tests | Ready to graduate | Flaky (2 or more of last 5 checks) |
|---|---|---|---|---|
| summary.answer | 16 | 12 | - | regression 1 |
| analyst.call | 10 | 10 | - | regression 2 |
| v3.page | 66 | 12 | - | - |
| v3.image | 3 | 12 | - | - |

## Regression-set check

PASS: no regression test fails. FAIL: a test that passed before fails now -- a bug in this version, except on a set's first check, where it passed only in the production run it was added from (see the unit's lines). Flaky tests (pass some repetitions, fail others) are listed but don't fail the check.

- **summary.answer** regression set (commit-10c3ede): **PASS**
  - Passed every repetition: 9 of 12 (75%) scored tests; flaky: 3
  - Against the last known good (commit-23507b2), on the 2 tests both ran: 50% now vs 50% then
  - Flaky (passed some repetitions, failed others; not counted as a failure): U11.SI · What are the compensation packages of the management team? (test `55cbe524-db62-479b-8c4d-c5b6aa3b7053`); G13.SI · What is the company's core business and how does the company make money (i.e. wh (test `96151a32-2f1e-4db0-96ce-31c9298f5b01`); ME8U.SI · What (products/services/customer profile/geographical segments) are the largest  (test `edd142a0-7d9c-4d56-8dfe-37c1ccc42db1`)
  - Flaky in 2 or more of the last 5 checks: 1 test(s) -- likely judge variance; look at the judge's reasons on them: U11.SI · What are the compensation packages of the management team? (test `55cbe524-db62-479b-8c4d-c5b6aa3b7053`)
  - LangSmith experiment: `sgx-workflow-v2-summary.answer-regression-commit-10c3ede-01229118` -- open
- **analyst.call** regression set (commit-10c3ede): **PASS**
  - Passed every repetition: 7 of 10 (70%) scored tests; flaky: 3
  - Against the last known good (commit-23507b2), on the 1 tests both ran: 100% now vs 100% then
  - Flaky (passed some repetitions, failed others; not counted as a failure): BS6.SI · management (test `3792daae-01b5-4016-a0ba-c2a54c8d92dd`); G13.SI · business (test `cc25b07c-e31a-4ea3-a25a-a8f6c2b14a5a`); ME8U.SI · quant (test `d860f3a2-e8e1-4b61-b933-57145caf0c11`)
  - Flaky in 2 or more of the last 5 checks: 2 test(s) -- likely judge variance; look at the judge's reasons on them: test `84658eeb-3db8-4139-824b-bb7b288d4db6` (no longer in this set); G13.SI · business (test `cc25b07c-e31a-4ea3-a25a-a8f6c2b14a5a`)
  - Below faithfulness 0.95 in at least one repetition: 2 of 10 tests
  - LangSmith experiment: `sgx-workflow-v2-analyst.call-regression-commit-10c3ede-5e1e7bc8` -- open
- **v3.page** regression set (commit-10c3ede): **PASS**
  - Passed every repetition: 11 of 12 (92%) scored tests; flaky: 1
  - Against the last known good (commit-23507b2), on the 2 tests both ran: 100% now vs 100% then
  - Flaky (passed some repetitions, failed others; not counted as a failure): N2IU.SI - Mapletree Pan Asia Commercial Trust_2025_AR.pdf · page 173 (test `ec8b251c-25d2-408a-8e2e-63d0a87527e0`)
  - Below faithfulness 0.95 in at least one repetition: 1 of 12 tests
  - LangSmith experiment: `sgx-workflow-v2-v3.page-regression-commit-10c3ede-c067d4af` -- open
- **v3.image** regression set (commit-10c3ede): **PASS**
  - Passed every repetition: 12 of 12 (100%) scored tests
  - Against the last known good (commit-23507b2), on the 2 tests both ran: 100% now vs 50% then
  - LangSmith experiment: `sgx-workflow-v2-v3.image-regression-commit-10c3ede-cd7bd9a9` -- open

## Judge calibration

Your `human` scores vs the code checks and judge on their own. A metric is trusted to gate once 10 of its fails are reviewed and at most 20% were overruled. Also: `python -m evals.calibrate`.

**Cut-off: runs from 2026-11-20** (`EVAL_TRENDS_SINCE`; when V2's checks started). The tables below count only runs, and your reviews of runs, dated from then.

**Counted: 248 review(s)** of runs from 2026-11-20. Reviews per company: F03.SI (Food Empire) 96, ME8U.SI (Mapletree Industrial Trust) 47, BS6.SI (Yangzijiang Shipbuilding) 37, U11.SI (United Overseas Bank) 35, G13.SI (Genting Singapore) 27; stock screening only: 544.SI 5, 9A4U.SI 1.

**Not counted: 53 review(s)** of runs before 2026-11-20. Reviews per company: J69U.SI (Frasers Centrepoint Trust) 50; stock screening only: 544.SI 1, 9A4U.SI 1, ME8U.SI (Mapletree Industrial Trust) 1.

In both lists: 544.SI, 9A4U.SI, ME8U.SI (Mapletree Industrial Trust). You reviewed runs of them from before and after the cut-off; only the later reviews count.

The reviews not counted are still in the cases file's sheets, and the cut-off notebook shows calibration from any date.

Judge verdicts: stored verdicts on 186 reviewed runs (the judge current when each run was scored); 62 with no judge score (nothing to judge, or no judge for the unit: code checks only).

| Unit | Companies | Reviewed | Agreed | False fails (of automated fails) | False passes (of spot-checked passes) | Not scored |
|---|---|---|---|---|---|---|
| analyst.call | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), U11.SI (United Overseas Bank) | 20 | 19 of 20 (95%) | 1 of 5 (20%) | 0 of 15 (0%) | 0 |
| search.stock | 544.SI, 9A4U.SI, ME8U.SI (Mapletree Industrial Trust) | 13 | 0 of 13 (0%) | 13 of 13 (100%) | unknown (no spot checks scored yet) | 0 |
| summary.answer | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), U11.SI (United Overseas Bank) | 43 | 35 of 43 (81%) | 8 of 18 (44%) | 0 of 25 (0%) | 0 |
| v3.image | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), U11.SI (United Overseas Bank) | 26 | 25 of 26 (96%) | 1 of 3 (33%) | 0 of 23 (0%) | 0 |
| v3.page | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), U11.SI (United Overseas Bank) | 146 | 88 of 146 (60%) | 55 of 93 (59%) | 3 of 53 (6%) | 0 |

How kappa is worked out:

- **Formula**: kappa = (observed agreement - chance agreement) / (1 - chance agreement). 1 = the automated verdict always agrees with you, 0 = no more often than chance, below 0 = less often than chance.
- **Observed agreement**: the share of runs where the automated verdict and yours match. **Chance agreement**: (its fail rate x your fail rate) + (its pass rate x your pass rate). Each reviewed run is weighted to stand for the runs like it that you didn't review.
- **Words**: up to 0 poor, 0.2 slight, 0.4 fair, 0.6 moderate, 0.8 substantial, above 0.8 almost perfect.
- **Grey case, "n/a: no real problems found yet"**: you found nothing wrong in any run you reviewed, so the formula gives 0 however good the judge is. Example: you overrule its 2 fails and agree with its 57 passes. Observed agreement is 57/59 = 96.6%, and because you always say "fine", chance agreement is 96.6% too, so kappa = 0. That isn't poor agreement: it can't be measured until you find a real problem, so it's shown as n/a. Read the passes you agreed with and Fail precision instead.

How fail precision and fail recall are worked out (the columns after each):

- **Fail precision** = fails you agreed with / judge fails you reviewed. When the judge (or check) says fail, how often it's right. Not weighted: every fail stands for the same number of runs, so the weight cancels. "Judge fails in all" is every fail, reviewed or not, for scale.
- **Fail recall** = fails you agreed with (weighted) / (fails you agreed with (weighted) + passes you disagreed with (weighted)). Of the real problems, the share it caught. Weighted, because you review most fails but few passes: each reviewed run is multiplied by how many runs like it it stands for (all fails / reviewed fails, all passes / reviewed passes; per metric, the same within each group of run fail/pass x metric fail/pass).
- Fails you overruled (false alarms) count only in precision; passes you disagreed with (misses) only in recall.

Agreement with you, per unit (Cohen's kappa, weighted so reviewed fails and spot checks stand for all the unit's fails and passes; fail precision = a fail is a real problem; fail recall = a real problem gets a fail; runs from 2026-11-20):

| Unit | Kappa | 95% interval | Fail precision | Fail recall | Fails reviewed | Passes reviewed (spot checks) | Companies | Note |
|---|---|---|---|---|---|---|---|---|
| analyst.call | 0.85 (almost perfect) | 0.49 to 1.00 | 80% | 100% | 5 of 7 | 15 of 17 | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), U11.SI (United Overseas Bank) | rough: 15 of 15 spot checks, 20 of 30 reviews |
| search.stock | n/a | - | 0% | - | 13 of 13 | 0 of 0 | 544.SI, 9A4U.SI, ME8U.SI (Mapletree Industrial Trust) | n/a: no spot checks scored yet (only failed runs reviewed) |
| summary.answer | 0.63 (substantial) | 0.40 to 0.83 | 56% | 100% | 18 of 23 | 25 of 48 | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), U11.SI (United Overseas Bank) |  |
| v3.image | 0.80 (substantial) | 0.00 to 1.00 | 67% | 100% | 3 of 8 | 23 of 789 | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), U11.SI (United Overseas Bank) | rough: 23 of 15 spot checks, 26 of 30 reviews |
| v3.page | 0.39 (fair) | 0.23 to 0.56 | 41% | 55% | 93 of 156 | 53 of 906 | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), U11.SI (United Overseas Bank) |  |

How to read this table:

- **Verdict compared: the run's combined verdict** (`eval.combined`, worked out by score.combine): one pass or fail per run from all its metrics, the verdict the loop stores and queues fails from. Your human score (1 = acceptable, 0 = not) is compared with it. In order:
  - A run that errored fails.
  - Else, if any **code check** that counts scores below its pass mark, the run fails (the judges don't change that).
  - Else, if the unit's **main judge** didn't score the run (timeout, crash, over the image cap), it's not scored: neither pass nor fail, and left out of this table.
  - Else, if any **judge metric** scores below its pass mark, the run fails; otherwise it passes.
  - **Info-only checks** (code.citation_coverage, code.no_evidence, code.numbers_on_page, code.ocr_line_order) are recorded but never fail a run. For your reviewed runs the verdict is worked out again from the current scores, with re-judged judge scores where a re-judge exists (the calibration report, calibration.md, names whose judge scores were used).
- **What counts towards each unit's verdict** (metrics scored on its reviewed runs, pass mark in brackets; a run fails if any is below its mark):
  - **analyst.call**: code checks: code.assessments_valid (1), code.complete (1), code.findings_cited (1), code.findings_pages_resolve (1), code.no_error (1). Judges: judge.citation_accuracy (0.9); judge.consistency (0.7); judge.faithfulness (0.95), main judge.
  - **search.stock**: code checks: code.pb_plausible (1), code.pe_plausible (1), code.range_valid (1), code.yield_consistent (1), code.yield_plausible (1). Judges: none (decided by the code checks alone).
  - **summary.answer**: code checks: code.citations_present (1), code.citations_resolve (1), code.no_error (1). Judges: judge.answer_relevancy (0.7); judge.citation_accuracy (0.9); judge.faithfulness (0.95), main judge.
  - **v3.image**: code checks: code.no_error (1). Judges: judge.image_faithfulness (0.9), main judge.
  - **v3.page**: code checks: code.input_garbled (0.92), code.no_error (1), code.no_vacuous (1), code.ocr_coverage (0.9), code.ocr_number_coverage (0.8), code.ocr_numbers (0.9), code.ocr_table_number_coverage (0.9), code.ocr_words (0.95), code.page_matches_pdf (1). Judges: judge.faithfulness (0.95), main judge.
- **15 spot checks, 30 reviews** (the "rough" note): kappa is a first read until a unit has at least 15 spot checks (runs the automation passed that you scored) and 30 reviews in all (fails and spot checks). They're fixed thresholds (KAPPA_MIN_PASSES, KAPPA_MIN_REVIEWS in calibrate.py), not counts from your data: with no false pass in n spot checks, up to about 3/n of the runs the automation passed could still be real problems (95% confidence, the "rule of three"): ~20% at 15. That's a share of the passed runs, not of the real problems.
- **"n of N"** in Fails reviewed and Passes reviewed (in the cases file: Judge fails you reviewed and Judge fails in all, and Passes reviewed): N is every run of the unit the loop has scored (runs from 2026-11-20; its stored `eval.combined`, in sgx-workflow-v2, sgx-workflow-dev), n the ones you scored `human`. One report gives several runs (4 analyst calls, many pages or questions). A report is the annual report for v3 units, the company for the others:
  - analyst.call: 24 scored runs (7 fails, 17 passes) from 6 report(s) (BS6.SI, F03.SI, G13.SI, ME8U.SI, N2IU.SI, U11.SI); your 20 review(s) from 5 (BS6.SI, F03.SI, G13.SI, ME8U.SI, U11.SI)
  - search.stock: no scored-run totals (no judge for this unit), so N is just the runs you reviewed; your 13 review(s) from 3 (544.SI, 9A4U.SI, ME8U.SI)
  - summary.answer: 71 scored runs (23 fails, 48 passes) from 6 report(s) (BS6.SI, F03.SI, G13.SI, ME8U.SI, N2IU.SI, U11.SI); your 43 review(s) from 5 (BS6.SI, F03.SI, G13.SI, ME8U.SI, U11.SI)
  - v3.image: 797 scored runs (8 fails, 789 passes) from 6 report(s) (Food Empire - Food Empire_2025_AR.pdf, Genting Singapore - Genting Singapore_2025_AR.pdf, Mapletree Industrial Trust - Mapletree Industrial Trust_2025_AR.pdf, Mapletree Pan Asia Commercial Trust - Mapletree Pan Asia Commercial Trust_2025_AR.pdf, United Overseas Bank - United Overseas Bank_2025_AR.pdf, Yangzijiang Shipbuilding - Yangzijiang Shipbuilding_2025_AR.pdf); your 26 review(s) from 5 (Food Empire - Food Empire_2025_AR.pdf, Genting Singapore - Genting Singapore_2025_AR.pdf, Mapletree Industrial Trust - Mapletree Industrial Trust_2025_AR.pdf, United Overseas Bank - United Overseas Bank_2025_AR.pdf, Yangzijiang Shipbuilding - Yangzijiang Shipbuilding_2025_AR.pdf)
  - v3.page: 1062 scored runs (156 fails, 906 passes) from 6 report(s) (BS6.SI - Yangzijiang Shipbuilding_2025_AR.pdf, F03.SI - Food Empire_2025_AR.pdf, G13.SI - Genting Singapore_2025_AR.pdf, ME8U.SI - Mapletree Industrial Trust_2025_AR.pdf, N2IU.SI - Mapletree Pan Asia Commercial Trust_2025_AR.pdf, U11.SI - United Overseas Bank_2025_AR.pdf); your 146 review(s) from 5 (BS6.SI - Yangzijiang Shipbuilding_2025_AR.pdf, F03.SI - Food Empire_2025_AR.pdf, G13.SI - Genting Singapore_2025_AR.pdf, ME8U.SI - Mapletree Industrial Trust_2025_AR.pdf, U11.SI - United Overseas Bank_2025_AR.pdf)

Agreement with you per metric, within its unit (config.METRIC_KAPPA): the same kappa, fail precision and recall, but on one metric's verdict instead of the run's (runs from 2026-11-20):

| Unit | Metric | Kappa | 95% interval | Fail precision | Fail recall | Metric fails reviewed | Metric passes reviewed | Can't tell | Companies | Note |
|---|---|---|---|---|---|---|---|---|---|---|
| analyst.call | judge.citation_accuracy | 0.82 (almost perfect) | 0.43 to 1.00 | 80% | 100% | 5 of 7 | 8 of 9 (all metrics passed for 8 runs) | 0 | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), U11.SI (United Overseas Bank) | rough: 8 of 15 spot checks, 13 of 30 reviews |
| analyst.call | judge.faithfulness | n/a | - | - | - | 0 of 0 | 19 of 24 (all metrics passed for 15 runs) | 1 | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), U11.SI (United Overseas Bank) | n/a: no reviewed run where it failed |
| summary.answer | judge.answer_relevancy | 0.85 (almost perfect) | 0.38 to 1.00 | 75% | 100% | 4 of 5 | 39 of 65 (all metrics passed for 25 runs) | 0 | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), U11.SI (United Overseas Bank) |  |
| summary.answer | judge.citation_accuracy | 0.68 (substantial) | 0.44 to 0.89 | 58% | 100% | 12 of 16 | 31 of 54 (all metrics passed for 25 runs) | 0 | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), U11.SI (United Overseas Bank) |  |
| summary.answer | judge.faithfulness | n/a | - | 0% | - | 2 of 2 | 41 of 68 (all metrics passed for 25 runs) | 0 | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), U11.SI (United Overseas Bank) | n/a: no real problems found yet |
| v3.image | judge.image_faithfulness | 0.29 (fair) | -0.09 to 0.79 | 33% | 32% | 3 of 8 | 23 of 129 (all metrics passed for 23 runs) | 0 | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), U11.SI (United Overseas Bank) | rough: 23 of 15 spot checks, 26 of 30 reviews |
| v3.page | judge.faithfulness | 0.45 (moderate) | 0.22 to 0.65 | 32% | 87% | 22 of 31 | 75 of 569 (all metrics passed for 37 runs) | 0 | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), U11.SI (United Overseas Bank) |  |

How your verdict on one metric is read from a review (first that applies):

- **Your note names the metric**: it decides, read against the verdict you saw when reviewing (the stored score, before any re-judge). "faithfulness correct" on a fail = a real problem; "faithfulness wrong" or "faithfulness missed" on a pass = a problem the judge missed.
- **You scored the run 1**: no problem, so the metric's pass was right (or its fail wrong).
- **You scored the run 0, it's the run's only failed metric, and your note names no other**: a real problem.
- **Otherwise: can't tell**, left out. A spot check you score 0 needs a note naming the metric it missed (e.g. "faithfulness missed: ...") to count.
- **"n of N"**: N is every run where the metric failed (or passed), from its stored score; n the reviewed ones it could use. "All metrics passed for k runs": k of those n are runs that passed overall (the "spot checks" in the Note column); in the rest this metric passed but another failed the run. Each review is weighted within its group (run fail/pass x metric fail/pass), as in the unit table.
- Each case, with its reason: the cases file's *Metric agreement* sheet.

| Metric | Fail was right | Fail was wrong | Ambiguous (several metrics failed, no note) | Rating | Companies |
|---|---|---|---|---|---|
| code.ocr_words | 13 | 26 | 0 | not trusted (26 of 39 fails overruled) | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), U11.SI (United Overseas Bank) |
| code.ocr_coverage | 13 | 13 | 0 | not trusted (13 of 26 fails overruled) | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), U11.SI (United Overseas Bank) |
| judge.faithfulness | 7 | 17 | 0 | not trusted (17 of 24 fails overruled) | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), U11.SI (United Overseas Bank) |
| judge.citation_accuracy | 11 | 6 | 0 | not trusted (6 of 17 fails overruled) | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), U11.SI (United Overseas Bank) |
| code.ocr_numbers | 7 | 6 | 0 | not trusted (6 of 13 fails overruled) | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), U11.SI (United Overseas Bank) |
| code.pe_plausible | 0 | 13 | 0 | not trusted (13 of 13 fails overruled) | 544.SI, 9A4U.SI, ME8U.SI (Mapletree Industrial Trust) |
| code.ocr_table_number_coverage | 8 | 4 | 1 | not trusted (4 of 12 fails overruled) | F03.SI (Food Empire), ME8U.SI (Mapletree Industrial Trust), U11.SI (United Overseas Bank) |
| judge.answer_relevancy | 3 | 1 | 0 | too few reviews (4 of 10) | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore) |
| code.input_garbled | 4 | 0 | 0 | too few reviews (4 of 10) | F03.SI (Food Empire) |
| judge.image_faithfulness | 1 | 2 | 0 | too few reviews (3 of 10) | F03.SI (Food Empire), ME8U.SI (Mapletree Industrial Trust) |
| code.ocr_number_coverage | 3 | 0 | 0 | too few reviews (3 of 10) | ME8U.SI (Mapletree Industrial Trust), U11.SI (United Overseas Bank) |
| code.no_vacuous | 0 | 0 | 1 | too few reviews (0 of 10) | ME8U.SI (Mapletree Industrial Trust) |

Per unit (a metric can judge different tasks, e.g. judge.faithfulness in v3.page, summary.answer and analyst.call; a unit's gate should rely on its own rating):

| Unit | Metric | Fail was right | Fail was wrong | Ambiguous | Rating | Companies |
|---|---|---|---|---|---|---|
| analyst.call | judge.citation_accuracy | 4 | 1 | 0 | too few reviews (5 of 10) | F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), U11.SI (United Overseas Bank) |
| search.stock | code.pe_plausible | 0 | 13 | 0 | not trusted (13 of 13 fails overruled) | 544.SI, 9A4U.SI, ME8U.SI (Mapletree Industrial Trust) |
| summary.answer | judge.citation_accuracy | 7 | 5 | 0 | not trusted (5 of 12 fails overruled) | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), ME8U.SI (Mapletree Industrial Trust), U11.SI (United Overseas Bank) |
| summary.answer | judge.answer_relevancy | 3 | 1 | 0 | too few reviews (4 of 10) | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore) |
| summary.answer | judge.faithfulness | 0 | 2 | 0 | too few reviews (2 of 10) | BS6.SI (Yangzijiang Shipbuilding), ME8U.SI (Mapletree Industrial Trust) |
| v3.image | judge.image_faithfulness | 1 | 2 | 0 | too few reviews (3 of 10) | F03.SI (Food Empire), ME8U.SI (Mapletree Industrial Trust) |
| v3.page | code.ocr_words | 13 | 26 | 0 | not trusted (26 of 39 fails overruled) | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), U11.SI (United Overseas Bank) |
| v3.page | code.ocr_coverage | 13 | 13 | 0 | not trusted (13 of 26 fails overruled) | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), U11.SI (United Overseas Bank) |
| v3.page | judge.faithfulness | 7 | 15 | 0 | not trusted (15 of 22 fails overruled) | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), U11.SI (United Overseas Bank) |
| v3.page | code.ocr_numbers | 7 | 6 | 0 | not trusted (6 of 13 fails overruled) | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), U11.SI (United Overseas Bank) |
| v3.page | code.ocr_table_number_coverage | 8 | 4 | 1 | not trusted (4 of 12 fails overruled) | F03.SI (Food Empire), ME8U.SI (Mapletree Industrial Trust), U11.SI (United Overseas Bank) |
| v3.page | code.input_garbled | 4 | 0 | 0 | too few reviews (4 of 10) | F03.SI (Food Empire) |
| v3.page | code.ocr_number_coverage | 3 | 0 | 0 | too few reviews (3 of 10) | ME8U.SI (Mapletree Industrial Trust), U11.SI (United Overseas Bank) |
| v3.page | code.no_vacuous | 0 | 0 | 1 | too few reviews (0 of 10) | ME8U.SI (Mapletree Industrial Trust) |

Every case (input, output, metric comment, your score and note, link): `evals/output/calibration_cases.xlsx`

2 reviewed run(s) failed several metrics and the note doesn't say which were right; add e.g. "faithfulness fail correct; completeness wrong" to the Reviewer Note:
- v3.page · ME8U.SI - Mapletree Industrial Trust_2025_AR.pdf · page 97 (run `01a23a2e-d262-7622-9048-e76e667164a4`): code.no_vacuous
- v3.page · ME8U.SI - Mapletree Industrial Trust_2025_AR.pdf · page 48 (run `01a23a2c-9209-7a53-8034-b9efd21e6606`): code.ocr_table_number_coverage

## Metric trends

Each metric's score over runs dated 2026-11-20 to now (`EVAL_TRENDS_SINCE`), with 95% intervals that resample reports; they narrow as reports accumulate.

| Unit | Metric | Mean [95% interval] | Pass rate [95% interval] | Pass mark | Runs | Reports | Run dates | Note | Kappa with you |
|---|---|---|---|---|---|---|---|---|---|
| analyst.call | code.assessments_valid | 1.000 [1.000-1.000] | - | - | 12 | 6 | 2026-11-23 to 2026-12-18 |  | - |
| analyst.call | code.citation_coverage | 0.989 [0.976-1.000] | - | - | 12 | 6 | 2026-11-23 to 2026-12-18 |  | - |
| analyst.call | code.complete | 1.000 [1.000-1.000] | - | - | 12 | 6 | 2026-11-23 to 2026-12-18 |  | - |
| analyst.call | code.findings_cited | 1.000 [1.000-1.000] | - | - | 12 | 6 | 2026-11-23 to 2026-12-18 |  | - |
| analyst.call | code.findings_pages_resolve | 1.000 [1.000-1.000] | - | - | 16 | 6 | 2026-11-23 to 2026-12-18 |  | - |
| analyst.call | code.no_error | 1.000 [1.000-1.000] | - | - | 24 | 6 | 2026-11-23 to 2026-12-18 |  | - |
| analyst.call | judge.citation_accuracy | 0.740 [0.665-0.827] | 56% [35%-75%] | 0.9 | 16 | 6 | 2026-11-23 to 2026-12-18 |  | 0.82 (almost perfect), rough |
| analyst.call | judge.consistency | 0.900 [0.833-0.967] | 100% [100%-100%] | 0.7 | 12 | 6 | 2026-11-23 to 2026-12-18 |  | - |
| analyst.call | judge.faithfulness | 0.994 [0.988-0.998] | 100% [100%-100%] | 0.95 | 24 | 6 | 2026-11-23 to 2026-12-18 |  | n/a: no reviewed run where it failed |
| extraction.company | code.fiscal_year_current | 1.000 [1.000-1.000] | - | - | 5 | 5 | 2026-11-23 to 2026-12-08 |  | - |
| extraction.company | code.no_error | 1.000 [1.000-1.000] | - | - | 5 | 5 | 2026-11-23 to 2026-12-08 |  | - |
| extraction.company | code.report_found | 1.000 [1.000-1.000] | - | - | 5 | 5 | 2026-11-23 to 2026-12-08 |  | - |
| search.stock | code.pb_plausible | 1.000 [1.000-1.000] | - | - | 541 | 99 | 2026-11-20 to 2026-12-08 |  | - |
| search.stock | code.pe_plausible | 0.976 [0.941-1.000] | - | - | 541 | 99 | 2026-11-20 to 2026-12-08 |  | - |
| search.stock | code.range_valid | 1.000 [1.000-1.000] | - | - | 541 | 99 | 2026-11-20 to 2026-12-08 |  | - |
| search.stock | code.yield_consistent | 1.000 [1.000-1.000] | - | - | 495 | 89 | 2026-11-20 to 2026-12-08 |  | - |
| search.stock | code.yield_plausible | 1.000 [1.000-1.000] | - | - | 541 | 99 | 2026-11-20 to 2026-12-08 |  | - |
| summary.answer | code.citation_coverage | 0.975 [0.949-0.995] | - | - | 70 | 6 | 2026-11-23 to 2026-12-18 |  | - |
| summary.answer | code.citations_present | 1.000 [1.000-1.000] | - | - | 70 | 6 | 2026-11-23 to 2026-12-18 |  | - |
| summary.answer | code.citations_resolve | 1.000 [1.000-1.000] | - | - | 70 | 6 | 2026-11-23 to 2026-12-18 |  | - |
| summary.answer | code.no_error | 1.000 [1.000-1.000] | - | - | 71 | 6 | 2026-11-23 to 2026-12-18 |  | - |
| summary.answer | judge.answer_relevancy | 0.948 [0.922-0.972] | 93% [88%-97%] | 0.7 | 70 | 6 | 2026-11-23 to 2026-12-18 |  | 0.85 (almost perfect) |
| summary.answer | judge.citation_accuracy | 0.952 [0.934-0.974] | 77% [69%-87%] | 0.9 | 70 | 6 | 2026-11-23 to 2026-12-18 |  | 0.68 (substantial) |
| summary.answer | judge.faithfulness | 0.993 [0.986-1.000] | 97% [94%-100%] | 0.95 | 70 | 6 | 2026-11-23 to 2026-12-18 |  | n/a: no real problems found yet |
| v3.image | code.no_error | 1.000 [1.000-1.000] | - | - | 810 | 6 | 2026-11-23 to 2026-12-18 |  | - |
| v3.image | judge.image_faithfulness | 0.977 [0.965-0.990] | 94% [89%-99%] | 0.9 | 137 | 6 | 2026-11-23 to 2026-12-18 |  | 0.29 (fair), rough |
| v3.page | code.input_garbled | 0.990 [0.971-0.999] | 96% [87%-100%] | 0.92 | 1035 | 6 | 2026-11-23 to 2026-12-18 |  | - |
| v3.page | code.no_error | 1.000 [1.000-1.000] | - | - | 1062 | 6 | 2026-11-23 to 2026-12-18 |  | - |
| v3.page | code.no_vacuous | 0.999 [0.997-1.000] | - | - | 1062 | 6 | 2026-11-23 to 2026-12-18 |  | - |
| v3.page | code.numbers_on_page | 0.994 [0.985-0.999] | - | - | 524 | 6 | 2026-11-23 to 2026-12-18 |  | - |
| v3.page | code.ocr_coverage | 0.983 [0.972-0.989] | 97% [93%-99%] | 0.9 | 942 | 6 | 2026-11-23 to 2026-12-18 |  | - |
| v3.page | code.ocr_line_order | 0.978 [0.947-0.994] | - | - | 839 | 6 | 2026-11-23 to 2026-12-18 |  | - |
| v3.page | code.ocr_number_coverage | 0.989 [0.984-0.996] | 98% [97%-100%] | 0.8 | 265 | 6 | 2026-11-23 to 2026-12-18 |  | - |
| v3.page | code.ocr_numbers | 0.996 [0.993-0.998] | 98% [98%-99%] | 0.9 | 969 | 6 | 2026-11-23 to 2026-12-18 |  | - |
| v3.page | code.ocr_table_number_coverage | 0.986 [0.981-0.994] | 96% [93%-98%] | 0.9 | 468 | 6 | 2026-11-23 to 2026-12-18 |  | - |
| v3.page | code.ocr_words | 0.991 [0.984-0.995] | 96% [88%-98%] | 0.95 | 944 | 6 | 2026-11-23 to 2026-12-18 |  | - |
| v3.page | code.page_matches_pdf | 1.000 [1.000-1.000] | - | - | 1042 | 6 | 2026-11-23 to 2026-12-18 |  | - |
| v3.page | judge.faithfulness | 0.992 [0.990-0.994] | 95% [93%-96%] | 0.95 | 600 | 6 | 2026-11-23 to 2026-12-18 |  | 0.45 (moderate) |

Kappa with you: how far the metric's verdict agrees with your reviews (judge calibration, agreement per metric); "-" = not measured for that metric (config.METRIC_KAPPA).

Week by week and every score: `evals/output/metric_scores.xlsx` (notebook: `evals/metric_trends.ipynb`).

## Unit tests (code-only rules)

- **search.rules**: **PASS** -- 44 of 44 tests passed (dataset `sgx-workflow-v2-search.rules`) -- LangSmith

## Token cost of this evaluation

Estimated from list prices (`PRICES_PER_M_TOKENS` in orchestrator/app/config.py): the gpt-5.6-luna judge's calls, and the regression checks' Gemini re-runs of the agents. All evaluations: sheet Evaluation of orchestrator/data/token_costs.xlsx.

| Kind / agent / stage / model | Calls | Input tokens | Output tokens | Est. cost (USD) |
|---|---|---|---|---|
| judge (OpenAI) · evals · eval.patterns · gpt-5.6-luna | 5 | 3,963 | 1,421 | $0.0025 |
| judge (OpenAI) · evals · judge.answer_relevancy · gpt-5.6-luna | 105 | 61,973 | 29,524 | $0.0478 |
| judge (OpenAI) · evals · judge.citation_accuracy · gpt-5.6-luna | 57 | 264,346 | 32,941 | $0.0924 |
| judge (OpenAI) · evals · judge.consistency · gpt-5.6-luna | 24 | 74,179 | 6,777 | $0.0230 |
| judge (OpenAI) · evals · judge.faithfulness · gpt-5.6-luna | 796 | 1,134,334 | 491,071 | $0.8162 |
| judge (OpenAI) · evals · judge.image_faithfulness · gpt-5.6-luna | 65 | 62,946 | 66,684 | $0.0926 |
| **judge (OpenAI): subtotal** | 1,052 | 1,601,741 | 628,418 | **$1.0744** |
| regression re-run (Gemini) · Research_Agent_V3 · Eval regression · gemini-3.5-flash-lite | 48 | 106,856 | 21,652 | $0.0862 |
| regression re-run (Gemini) · analyst_agent · Eval regression · gemini-3.5-flash-lite | 20 | 109,768 | 32,994 | $0.1154 |
| regression re-run (Gemini) · summary_agent · Writing Summary · gemini-3.5-flash-lite | 24 | 82,316 | 8,961 | $0.0471 |
| **regression re-run (Gemini): subtotal** | 92 | 298,940 | 63,607 | **$0.2487** |
| **Total** | 1,144 | 1,900,681 | 692,025 | **$1.3231** |

## Your checkpoint decisions

- watchlist (research-N2IU.SI-2026-12-18_161436): approved: N2IU.SI; approved_by: reviewer
