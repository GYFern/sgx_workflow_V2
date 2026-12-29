# Judge calibration -- 2026-12-23 17:26

Your `human` scores vs the code checks and gpt-5.6-luna judge on their own (projects sgx-workflow-v2, sgx-workflow-dev).

**Cut-off: runs from 2026-11-20** (`EVAL_TRENDS_SINCE`; when V2's checks started). The tables below count only runs, and your reviews of runs, dated from then.

**Counted: 301 review(s)** of runs from 2026-11-20. Reviews per company: F03.SI (Food Empire) 96, N2IU.SI (Mapletree Pan Asia Commercial Trust) 53, ME8U.SI (Mapletree Industrial Trust) 47, BS6.SI (Yangzijiang Shipbuilding) 37, U11.SI (United Overseas Bank) 35, G13.SI (Genting Singapore) 27; stock screening only: 544.SI 5, 9A4U.SI 1.

**Not counted: 53 review(s)** of runs before 2026-11-20. Reviews per company: J69U.SI (Frasers Centrepoint Trust) 50; stock screening only: 544.SI 1, 9A4U.SI 1, ME8U.SI (Mapletree Industrial Trust) 1.

In both lists: 544.SI, 9A4U.SI, ME8U.SI (Mapletree Industrial Trust). You reviewed runs of them from before and after the cut-off; only the later reviews count.

The reviews not counted are still in the cases file's sheets, and the cut-off notebook shows calibration from any date.

Judge verdicts: stored verdicts on 228 reviewed runs (the judge current when each run was scored); 73 with no judge score (nothing to judge, or no judge for the unit: code checks only).

| Unit | Companies | Reviewed | Agreed | False fails (of automated fails) | False passes (of spot-checked passes) | Not scored |
|---|---|---|---|---|---|---|
| analyst.call | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), N2IU.SI (Mapletree Pan Asia Commercial Trust), U11.SI (United Overseas Bank) | 24 | 22 of 24 (92%) | 2 of 7 (29%) | 0 of 17 (0%) | 0 |
| search.stock | 544.SI, 9A4U.SI, ME8U.SI (Mapletree Industrial Trust) | 13 | 0 of 13 (0%) | 13 of 13 (100%) | unknown (no spot checks scored yet) | 0 |
| summary.answer | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), N2IU.SI (Mapletree Pan Asia Commercial Trust), U11.SI (United Overseas Bank) | 53 | 41 of 53 (77%) | 11 of 23 (48%) | 1 of 30 (3%) | 0 |
| v3.image | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), N2IU.SI (Mapletree Pan Asia Commercial Trust), U11.SI (United Overseas Bank) | 36 | 32 of 36 (89%) | 4 of 8 (50%) | 0 of 28 (0%) | 0 |
| v3.page | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), N2IU.SI (Mapletree Pan Asia Commercial Trust), U11.SI (United Overseas Bank) | 175 | 108 of 175 (62%) | 64 of 117 (55%) | 3 of 58 (5%) | 0 |

Ready to gate: which metrics could fail a regression check on their own (runs from 2026-11-20):

| Unit | Metric | Ready to gate | 1. Agrees with you (kappa) | 2. Fails trusted | 3. Stable in regression checks |
|---|---|---|---|---|---|
| analyst.call | judge.citation_accuracy | no | no: 0.74, but rough: 9 of 15 spot checks, 16 of 30 reviews | no: too few reviews (7 of 10) | no: not measured yet (from the next regression check) |
| analyst.call | judge.faithfulness | no | no: n/a: no reviewed run where it failed | no: no reviewed fails yet | no: not measured yet (from the next regression check) |
| summary.answer | judge.answer_relevancy | no | yes: 0.88, interval 0.55 to 1.00 | no: too few reviews (5 of 10) | no: not measured yet (from the next regression check) |
| summary.answer | judge.citation_accuracy | no | no: 0.61, interval from 0.34 (needs 0.40) | no: not trusted (8 of 16 fails overruled) | no: not measured yet (from the next regression check) |
| summary.answer | judge.faithfulness | no | no: -0.03 (needs 0.60) | no: too few reviews (2 of 10) | no: not measured yet (from the next regression check) |
| v3.image | judge.image_faithfulness | no | no: 0.23 (needs 0.60) | no: too few reviews (8 of 10) | no: not measured yet (from the next regression check) |
| v3.page | judge.faithfulness | no | no: 0.56 (needs 0.60) | no: not trusted (18 of 31 fails overruled) | no: not measured yet (from the next regression check) |

How to read this table:

- **Ready to gate**: whether this metric could fail its unit's regression check on its own, without you reviewing its fails first. Nothing acts on it yet: every regression FAIL still needs your look.
- **1. Agrees with you**: kappa with you at least 0.60 (substantial) and its 95% interval starting at 0.40 or more, past the "rough" minimum of reviews (the per-metric agreement table). Kappa counts reviewed fails and passes, so a metric that misses problems can't meet it.
- **2. Fails trusted**: of its reviewed fails in this unit, at most 20% were overruled by you, with at least 10 reviewed (the per-unit rating table). Kappa can be substantial while many fails are false alarms (high recall, many clean passes), and a false alarm blocks a good change, so this is checked on its own.
- **3. Stable in regression checks**: it didn't flip (fail in one repetition of a test, pass in the other) on the same test in 2 or more of the unit's last 5 regression checks. A metric that flips would block and unblock the same change at random. Recorded from 2026-12-23: until a regression check has run since, it reads "not measured yet".
- Only the metrics with their own kappa (config.METRIC_KAPPA) are listed: the judges. The code checks rarely fail, so they'd seldom reach enough reviews to qualify this way.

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
| analyst.call | 0.78 (substantial) | 0.36 to 1.00 | 71% | 100% | 7 of 7 | 17 of 17 | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), N2IU.SI (Mapletree Pan Asia Commercial Trust), U11.SI (United Overseas Bank) | rough: 17 of 15 spot checks, 24 of 30 reviews |
| search.stock | n/a | - | 0% | - | 13 of 13 | 0 of 0 | 544.SI, 9A4U.SI, ME8U.SI (Mapletree Industrial Trust) | n/a: no spot checks scored yet (only failed runs reviewed) |
| summary.answer | 0.55 (moderate) | 0.32 to 0.74 | 52% | 88% | 23 of 23 | 30 of 48 | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), N2IU.SI (Mapletree Pan Asia Commercial Trust), U11.SI (United Overseas Bank) |  |
| v3.image | 0.66 (substantial) | 0.22 to 0.93 | 50% | 100% | 8 of 8 | 28 of 789 | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), N2IU.SI (Mapletree Pan Asia Commercial Trust), U11.SI (United Overseas Bank) |  |
| v3.page | 0.45 (moderate) | 0.31 to 0.60 | 45% | 60% | 117 of 156 | 58 of 906 | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), N2IU.SI (Mapletree Pan Asia Commercial Trust), U11.SI (United Overseas Bank) |  |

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
  - analyst.call: 24 scored runs (7 fails, 17 passes) from 6 report(s) (BS6.SI, F03.SI, G13.SI, ME8U.SI, N2IU.SI, U11.SI); your 24 review(s) from 6 (BS6.SI, F03.SI, G13.SI, ME8U.SI, N2IU.SI, U11.SI)
  - search.stock: no scored-run totals (no judge for this unit), so N is just the runs you reviewed; your 13 review(s) from 3 (544.SI, 9A4U.SI, ME8U.SI)
  - summary.answer: 71 scored runs (23 fails, 48 passes) from 6 report(s) (BS6.SI, F03.SI, G13.SI, ME8U.SI, N2IU.SI, U11.SI); your 53 review(s) from 6 (BS6.SI, F03.SI, G13.SI, ME8U.SI, N2IU.SI, U11.SI)
  - v3.image: 797 scored runs (8 fails, 789 passes) from 6 report(s) (Food Empire - Food Empire_2025_AR.pdf, Genting Singapore - Genting Singapore_2025_AR.pdf, Mapletree Industrial Trust - Mapletree Industrial Trust_2025_AR.pdf, Mapletree Pan Asia Commercial Trust - Mapletree Pan Asia Commercial Trust_2025_AR.pdf, United Overseas Bank - United Overseas Bank_2025_AR.pdf, Yangzijiang Shipbuilding - Yangzijiang Shipbuilding_2025_AR.pdf); your 36 review(s) from 6 (Food Empire - Food Empire_2025_AR.pdf, Genting Singapore - Genting Singapore_2025_AR.pdf, Mapletree Industrial Trust - Mapletree Industrial Trust_2025_AR.pdf, Mapletree Pan Asia Commercial Trust - Mapletree Pan Asia Commercial Trust_2025_AR.pdf, United Overseas Bank - United Overseas Bank_2025_AR.pdf, Yangzijiang Shipbuilding - Yangzijiang Shipbuilding_2025_AR.pdf)
  - v3.page: 1062 scored runs (156 fails, 906 passes) from 6 report(s) (BS6.SI - Yangzijiang Shipbuilding_2025_AR.pdf, F03.SI - Food Empire_2025_AR.pdf, G13.SI - Genting Singapore_2025_AR.pdf, ME8U.SI - Mapletree Industrial Trust_2025_AR.pdf, N2IU.SI - Mapletree Pan Asia Commercial Trust_2025_AR.pdf, U11.SI - United Overseas Bank_2025_AR.pdf); your 175 review(s) from 6 (BS6.SI - Yangzijiang Shipbuilding_2025_AR.pdf, F03.SI - Food Empire_2025_AR.pdf, G13.SI - Genting Singapore_2025_AR.pdf, ME8U.SI - Mapletree Industrial Trust_2025_AR.pdf, N2IU.SI - Mapletree Pan Asia Commercial Trust_2025_AR.pdf, U11.SI - United Overseas Bank_2025_AR.pdf)

Agreement with you per metric, within its unit (config.METRIC_KAPPA): the same kappa, fail precision and recall, but on one metric's verdict instead of the run's (runs from 2026-11-20):

| Unit | Metric | Kappa | 95% interval | Fail precision | Fail recall | Metric fails reviewed | Metric passes reviewed | Can't tell | Companies | Note |
|---|---|---|---|---|---|---|---|---|---|---|
| analyst.call | judge.citation_accuracy | 0.74 (substantial) | 0.31 to 1.00 | 71% | 100% | 7 of 7 | 9 of 9 (all metrics passed for 9 runs) | 0 | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), N2IU.SI (Mapletree Pan Asia Commercial Trust), U11.SI (United Overseas Bank) | rough: 9 of 15 spot checks, 16 of 30 reviews |
| analyst.call | judge.faithfulness | n/a | - | - | - | 0 of 0 | 22 of 24 (all metrics passed for 17 runs) | 2 | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), N2IU.SI (Mapletree Pan Asia Commercial Trust), U11.SI (United Overseas Bank) | n/a: no reviewed run where it failed |
| summary.answer | judge.answer_relevancy | 0.88 (almost perfect) | 0.55 to 1.00 | 80% | 100% | 5 of 5 | 46 of 65 (all metrics passed for 29 runs) | 2 | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), N2IU.SI (Mapletree Pan Asia Commercial Trust), U11.SI (United Overseas Bank) |  |
| summary.answer | judge.citation_accuracy | 0.61 (substantial) | 0.34 to 0.82 | 50% | 100% | 16 of 16 | 35 of 54 (all metrics passed for 29 runs) | 2 | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), N2IU.SI (Mapletree Pan Asia Commercial Trust), U11.SI (United Overseas Bank) |  |
| summary.answer | judge.faithfulness | -0.03 (poor) | -0.04 to 0.00 | 0% | 0% | 2 of 2 | 49 of 68 (all metrics passed for 30 runs) | 2 | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), N2IU.SI (Mapletree Pan Asia Commercial Trust), U11.SI (United Overseas Bank) |  |
| v3.image | judge.image_faithfulness | 0.23 (fair) | -0.04 to 0.65 | 25% | 30% | 8 of 8 | 28 of 129 (all metrics passed for 28 runs) | 0 | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), N2IU.SI (Mapletree Pan Asia Commercial Trust), U11.SI (United Overseas Bank) |  |
| v3.page | judge.faithfulness | 0.56 (moderate) | 0.37 to 0.72 | 42% | 90% | 31 of 31 | 82 of 569 (all metrics passed for 42 runs) | 2 | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), N2IU.SI (Mapletree Pan Asia Commercial Trust), U11.SI (United Overseas Bank) |  |

How your verdict on one metric is read from a review (first that applies):

- **Your note names the metric**: it decides, read against the verdict you saw when reviewing (the stored score, before any re-judge). "faithfulness correct" on a fail = a real problem; "faithfulness wrong" or "faithfulness missed" on a pass = a problem the judge missed.
- **You scored the run 1**: no problem, so the metric's pass was right (or its fail wrong).
- **You scored the run 0, it's the run's only failed metric, and your note names no other**: a real problem.
- **Otherwise: can't tell**, left out. A spot check you score 0 needs a note naming the metric it missed (e.g. "faithfulness missed: ...") to count.
- **"n of N"**: N is every run where the metric failed (or passed), from its stored score; n the reviewed ones it could use. "All metrics passed for k runs": k of those n are runs that passed overall (the "spot checks" in the Note column); in the rest this metric passed but another failed the run. Each review is weighted within its group (run fail/pass x metric fail/pass), as in the unit table.
- Each case, with its reason: the cases file's *Metric agreement* sheet.

| Metric | Fail was right | Fail was wrong | Ambiguous (several metrics failed, no note) | Rating | Companies |
|---|---|---|---|---|---|
| code.ocr_words | 16 | 26 | 0 | not trusted (26 of 42 fails overruled) | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), N2IU.SI (Mapletree Pan Asia Commercial Trust), U11.SI (United Overseas Bank) |
| judge.faithfulness | 13 | 20 | 0 | not trusted (20 of 33 fails overruled) | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), N2IU.SI (Mapletree Pan Asia Commercial Trust), U11.SI (United Overseas Bank) |
| code.ocr_coverage | 13 | 17 | 0 | not trusted (17 of 30 fails overruled) | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), N2IU.SI (Mapletree Pan Asia Commercial Trust), U11.SI (United Overseas Bank) |
| judge.citation_accuracy | 13 | 10 | 0 | not trusted (10 of 23 fails overruled) | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), N2IU.SI (Mapletree Pan Asia Commercial Trust), U11.SI (United Overseas Bank) |
| code.ocr_table_number_coverage | 14 | 5 | 2 | not trusted (5 of 19 fails overruled) | F03.SI (Food Empire), ME8U.SI (Mapletree Industrial Trust), N2IU.SI (Mapletree Pan Asia Commercial Trust), U11.SI (United Overseas Bank) |
| code.ocr_numbers | 8 | 8 | 0 | not trusted (8 of 16 fails overruled) | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), N2IU.SI (Mapletree Pan Asia Commercial Trust), U11.SI (United Overseas Bank) |
| code.pe_plausible | 0 | 13 | 0 | not trusted (13 of 13 fails overruled) | 544.SI, 9A4U.SI, ME8U.SI (Mapletree Industrial Trust) |
| judge.image_faithfulness | 3 | 5 | 0 | too few reviews (8 of 10) | F03.SI (Food Empire), ME8U.SI (Mapletree Industrial Trust), N2IU.SI (Mapletree Pan Asia Commercial Trust) |
| judge.answer_relevancy | 4 | 1 | 0 | too few reviews (5 of 10) | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), N2IU.SI (Mapletree Pan Asia Commercial Trust) |
| code.ocr_number_coverage | 3 | 1 | 0 | too few reviews (4 of 10) | ME8U.SI (Mapletree Industrial Trust), N2IU.SI (Mapletree Pan Asia Commercial Trust), U11.SI (United Overseas Bank) |
| code.input_garbled | 4 | 0 | 0 | too few reviews (4 of 10) | F03.SI (Food Empire) |
| code.no_vacuous | 0 | 0 | 1 | too few reviews (0 of 10) | ME8U.SI (Mapletree Industrial Trust) |

Per unit (a metric can judge different tasks, e.g. judge.faithfulness in v3.page, summary.answer and analyst.call; a unit's gate should rely on its own rating):

| Unit | Metric | Fail was right | Fail was wrong | Ambiguous | Rating | Companies |
|---|---|---|---|---|---|---|
| analyst.call | judge.citation_accuracy | 5 | 2 | 0 | too few reviews (7 of 10) | F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), N2IU.SI (Mapletree Pan Asia Commercial Trust), U11.SI (United Overseas Bank) |
| search.stock | code.pe_plausible | 0 | 13 | 0 | not trusted (13 of 13 fails overruled) | 544.SI, 9A4U.SI, ME8U.SI (Mapletree Industrial Trust) |
| summary.answer | judge.citation_accuracy | 8 | 8 | 0 | not trusted (8 of 16 fails overruled) | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), ME8U.SI (Mapletree Industrial Trust), N2IU.SI (Mapletree Pan Asia Commercial Trust), U11.SI (United Overseas Bank) |
| summary.answer | judge.answer_relevancy | 4 | 1 | 0 | too few reviews (5 of 10) | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), N2IU.SI (Mapletree Pan Asia Commercial Trust) |
| summary.answer | judge.faithfulness | 0 | 2 | 0 | too few reviews (2 of 10) | BS6.SI (Yangzijiang Shipbuilding), ME8U.SI (Mapletree Industrial Trust) |
| v3.image | judge.image_faithfulness | 3 | 5 | 0 | too few reviews (8 of 10) | F03.SI (Food Empire), ME8U.SI (Mapletree Industrial Trust), N2IU.SI (Mapletree Pan Asia Commercial Trust) |
| v3.page | code.ocr_words | 16 | 26 | 0 | not trusted (26 of 42 fails overruled) | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), N2IU.SI (Mapletree Pan Asia Commercial Trust), U11.SI (United Overseas Bank) |
| v3.page | judge.faithfulness | 13 | 18 | 0 | not trusted (18 of 31 fails overruled) | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), N2IU.SI (Mapletree Pan Asia Commercial Trust), U11.SI (United Overseas Bank) |
| v3.page | code.ocr_coverage | 13 | 17 | 0 | not trusted (17 of 30 fails overruled) | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), N2IU.SI (Mapletree Pan Asia Commercial Trust), U11.SI (United Overseas Bank) |
| v3.page | code.ocr_table_number_coverage | 14 | 5 | 2 | not trusted (5 of 19 fails overruled) | F03.SI (Food Empire), ME8U.SI (Mapletree Industrial Trust), N2IU.SI (Mapletree Pan Asia Commercial Trust), U11.SI (United Overseas Bank) |
| v3.page | code.ocr_numbers | 8 | 8 | 0 | not trusted (8 of 16 fails overruled) | BS6.SI (Yangzijiang Shipbuilding), F03.SI (Food Empire), G13.SI (Genting Singapore), ME8U.SI (Mapletree Industrial Trust), N2IU.SI (Mapletree Pan Asia Commercial Trust), U11.SI (United Overseas Bank) |
| v3.page | code.input_garbled | 4 | 0 | 0 | too few reviews (4 of 10) | F03.SI (Food Empire) |
| v3.page | code.ocr_number_coverage | 3 | 1 | 0 | too few reviews (4 of 10) | ME8U.SI (Mapletree Industrial Trust), N2IU.SI (Mapletree Pan Asia Commercial Trust), U11.SI (United Overseas Bank) |
| v3.page | code.no_vacuous | 0 | 0 | 1 | too few reviews (0 of 10) | ME8U.SI (Mapletree Industrial Trust) |

Every case (input, output, metric comment, your score and note, link): `evals/output/calibration_cases.xlsx`

3 reviewed run(s) failed several metrics and the note doesn't say which were right; add e.g. "faithfulness fail correct; completeness wrong" to the Reviewer Note:
- v3.page · N2IU.SI - Mapletree Pan Asia Commercial Trust_2025_AR.pdf · page 117 (run `01a28845-138a-7d82-91da-b537e598abd8`): code.ocr_table_number_coverage
- v3.page · ME8U.SI - Mapletree Industrial Trust_2025_AR.pdf · page 97 (run `01a23a2e-d262-7622-9048-e76e667164a4`): code.no_vacuous
- v3.page · ME8U.SI - Mapletree Industrial Trust_2025_AR.pdf · page 48 (run `01a23a2c-9209-7a53-8034-b9efd21e6606`): code.ocr_table_number_coverage
