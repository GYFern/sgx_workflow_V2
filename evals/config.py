"""Settings for the eval pipeline. Keys and LANGSMITH_PROJECT come from
sgx_workflow/.env (via sgx_tracing), then the Windows environment."""

import os
import pathlib
import sys
import warnings

EVALS_DIR = pathlib.Path(__file__).resolve().parent
WORKFLOW_DIR = EVALS_DIR.parent
if str(WORKFLOW_DIR) not in sys.path:
    sys.path.insert(0, str(WORKFLOW_DIR))

import sgx_tracing  # noqa: E402 -- loads sgx_workflow/.env and the dev defaults

os.environ.setdefault("DEEPEVAL_TELEMETRY_OPT_OUT", "YES")  # DeepEval's usage telemetry off
# GPT-5.6-luna judge calls use structured outputs; when LangSmith's wrapper serializes the response for
# the trace, pydantic warns that `parsed` (e.g. Claims(...)) isn't the declared None. The trace is
# still right; the warning (one per judge call) is just noise in evals.log.
warnings.filterwarnings("ignore", message="Pydantic serializer warnings", category=UserWarning)

# "sgx-workflow-v2" for sgx_workflow_V2 (V1 is "sgx-workflow-dev") until a production project is
# introduced; every dataset, queue and experiment name starts with it, so versions never mix.
PROJECT = os.environ.get("LANGSMITH_PROJECT", sgx_tracing.DEFAULT_PROJECT)

JUDGE_MODEL = os.environ.get("EVAL_JUDGE_MODEL", "gpt-5.6-luna")
# Reasoning models (gpt-5*, o-series) accept only the default temperature; others judge at 0.
JUDGE_SAMPLING = {} if JUDGE_MODEL.startswith(("gpt-5", "o1", "o3", "o4")) else {"temperature": 0}
# Reasoning effort for the judge ("low", "medium", "high"; "" = the API's default for the model).
# Sent with every judge call: DeepEval's metrics and the custom judges alike.
JUDGE_REASONING_EFFORT = os.environ.get("EVAL_JUDGE_REASONING_EFFORT", "").strip().lower()
if JUDGE_REASONING_EFFORT:
    JUDGE_SAMPLING = {**JUDGE_SAMPLING, "reasoning_effort": JUDGE_REASONING_EFFORT}
# Faithfulness verdict rules: "deepeval" (its own: only a DIRECT contradiction is "no"; anything
# unsupported is "borderline", which counts as faithful) or "wording" (judge.WORDING_RULE added:
# an overgeneralised or reworded claim, or a wrong count or figure, is "no").
FAITHFULNESS_RULES = os.environ.get("EVAL_FAITHFULNESS_RULES", "deepeval").strip().lower()
JUDGE_WORKERS = int(os.environ.get("EVAL_JUDGE_WORKERS", 8))  # records scored in parallel

# Pass marks. A gating metric below its mark fails the record. Faithfulness
# is a hard minimum: EVERY answer must reach it (you chose this over an
# average), in the regression check as well.
FAITHFULNESS_MIN = float(os.environ.get("EVAL_FAITHFULNESS_MIN", 0.95))
THRESHOLDS = {
    "judge.faithfulness": FAITHFULNESS_MIN,
    "judge.answer_relevancy": 0.7,
    "judge.citation_accuracy": 0.9,
    "judge.consistency": 0.7,
    "judge.image_faithfulness": 0.9,
    "code.ocr_numbers": 0.9,
    # Reverse of ocr_numbers (numbers the OCR left out). On 2026-10-26, 12 of 287 Thai Bev
    # pages fell below 0.8: dropped table columns (p. 208, 326-328), chart labels the
    # description skipped (p. 6-10) and a page the OCR read no numbers from (p. 75).
    "code.ocr_number_coverage": 0.8,
    # The same check on pages with a table, stricter: a dropped column or header row loses only a
    # few numbers. On Thai Bev AR 2025 (2026-11-12) 15 of 213 table pages fall below 0.9, including
    # p. 208 (0.79, a 2024 column), p. 351 (0.80, a garbled header) and p. 215 (0.83, a column
    # and header row); p. 218 (0.946, a misaligned row) still passes.
    "code.ocr_table_number_coverage": 0.9,
    # V3's page text readable: 1 - share of mis-encoded words. 0.92 = the 8% at which the OCR word
    # checks stop trusting a text layer (checks.GARBLED_LAYER_SKIP). Food Empire AR 2025 (2026-12-02):
    # pages V3 took from its garbled text layer were 12-26% garbled; the 17 other reports' layers are
    # nearly all below 8%.
    "code.input_garbled": 0.92,
    # OCR word precision: repeated or garbled text. 16 of 379 Thai Bev pages below 0.95 (p. 351's
    # garbled header: 0.927); median 1.0.
    "code.ocr_words": 0.95,
    # OCR word coverage: text left out. Only severe loss separates from normal pages (median 0.971:
    # running headers alone cost a few percent): p. 212/214's missing headers 0.43-0.47, p. 75 0.40.
    # Not scored on brand pages. 34 Thai Bev pages below 0.9 once those are skipped.
    "code.ocr_coverage": 0.9,
}

# The traced evaluation units (sgx_tracing.unit names in the agents).
UNITS = ("search.stock", "extraction.company", "v3.image", "v3.page", "summary.answer", "analyst.call")
# v3.image: one Gemini description of a chart/image. Judged by GPT-5.6-luna looking at the image itself,
# loaded from V3's OCR cache; decorative and illegible images are skipped, and at most MAX_IMAGES are
# judged per loop (each is a vision call, ~$0.001-0.005).
MAX_IMAGES = int(os.environ.get("EVAL_MAX_IMAGES", 50))
V3_OCR_CACHE = WORKFLOW_DIR / "Research_Agent_V3" / "data" / "ocr_cache"
HUMAN_UNIT = "human.decision"  # your checkpoint answers (orchestrator)

# Units whose failures can become regression tests (once you score them human = 0):
# the ones whose LLM step can be re-run on frozen inputs. Search is plain code
# (unit tests); extraction searches the live web, so its results can't be replayed.
REGRESSION_UNITS = {
    "summary.answer": WORKFLOW_DIR / "summary_agent",
    "analyst.call": WORKFLOW_DIR / "analyst_agent",
    "v3.page": WORKFLOW_DIR / "Research_Agent_V3",
    "v3.image": WORKFLOW_DIR / "Research_Agent_V3",   # Gemini vision re-run on the frozen image
}
REPETITIONS = int(os.environ.get("EVAL_REPETITIONS", 2))  # LLM output varies; run each test twice

# Each unit's dataset has two splits (LangSmith dataset splits; moving a test is a metadata change):
#   dev         confirmed failures (you scored human = 0): the capability set. Run by hand while you change
#               an agent; "good" = its pass rate going up. A low pass rate is normal.
#   regression  cases the agents handle: graduated dev tests + a sample of passing production runs.
#               Run after every weekly run; "good" = every test passes.
DEV, REGRESSION = "dev", "regression"
SPLITS = (DEV, REGRESSION)
# A dev test that passed every repetition in this many dev checks in a row is ready to graduate.
GRADUATE_AFTER = int(os.environ.get("EVAL_GRADUATE_AFTER", 2))
# Seeding the regression set: passing runs added per unit per evaluation, up to a size cap
# (every regression test is re-run with Gemini, twice, on every weekly evaluation).
SEED_PER_RUN = int(os.environ.get("EVAL_SEED_PER_RUN", 2))
REGRESSION_MAX = int(os.environ.get("EVAL_REGRESSION_MAX", 20))
# Spot checks: passing runs per unit queued for your review each evaluation, so calibration can
# measure how often the judge passes something you'd fail (failures alone only show false fails).
SPOT_CHECKS = int(os.environ.get("EVAL_SPOT_CHECKS", 5))   # 5: enough passes reviewed for kappa within weeks
# Judge calibration: a metric is rated once you've reviewed this many of its fails.
CALIBRATION_MIN = int(os.environ.get("EVAL_CALIBRATION_MIN", 10))
CALIBRATION_MAX_FALSE_FAIL = 0.2   # "fails trusted" if at most this share of its fails were overruled by you
# Ready to gate (calibrate.gate_readiness): all three of kappa with you at least GATE_KAPPA_MIN with its
# 95% interval starting at GATE_KAPPA_LOW_MIN or more (past the "rough" minimum of reviews); fails trusted
# (above); and the metric not flipping on the same regression test in 2 or more of the last 5 checks.
GATE_KAPPA_MIN = 0.6
GATE_KAPPA_LOW_MIN = 0.4
# Calibration also gives these metrics their own kappa within the unit (calibrate.metric_agreement),
# beside the per-unit one: the metrics that matter most for gating.
METRIC_KAPPA = {
    "v3.page": ("judge.faithfulness",),
    "v3.image": ("judge.image_faithfulness",),
    "summary.answer": ("judge.faithfulness", "judge.answer_relevancy", "judge.citation_accuracy"),
    "analyst.call": ("judge.faithfulness", "judge.citation_accuracy"),
}
# Metric trends (trends.py): the report's reliable score per metric counts runs from this date
# ("YYYY-MM-DD"; "" = all). Default: V2's checks (OCR, image judge and analyst fixes) from 2026-11-20;
# earlier scores measured V1's checks.
TRENDS_SINCE = os.environ.get("EVAL_TRENDS_SINCE", "2026-11-20")
# Calibration (every table: counts, metric ratings, kappa per unit and per metric) counts your reviews and
# the scored runs they're weighted by from the same date, so it describes the checks the trends table
# shows. Only the cases file's case sheets list older reviews too.
KAPPA_SINCE = TRENDS_SINCE
# Earliest run date LangSmith's run queries look at ("YYYY-MM-DD"). Its v2 queries (smithdb.py) see
# only the last 24 hours unless given a start, so every "all history" lookup (your reviewed runs,
# calibration counts, metric trends) starts here. Before the first traced run = all history.
HISTORY_SINCE = os.environ.get("EVAL_HISTORY_SINCE", "2026-01-01")
# Projects whose human-reviewed runs also become dev tests: V1's, so the reviews you do there still count.
REVIEWS_FROM = tuple(p.strip() for p in os.environ.get("EVAL_REVIEWS_FROM", "sgx-workflow-dev").split(",")
                     if p.strip() and p.strip() != PROJECT)


OUTPUT_DIR = EVALS_DIR / "output"   # per-loop report.md + records.jsonl
DATA_DIR = EVALS_DIR / "data"       # baselines.json, history.json
BASELINES = DATA_DIR / "baselines.json"   # {"<dataset>:<split>": baseline}
HISTORY = DATA_DIR / "history.json"       # every dev/regression check's per-test results (graduation, flakiness)


def dataset_name(unit: str) -> str:
    """The LangSmith dataset holding `unit`'s tests, both splits (dev, regression), e.g. "sgx-workflow-v2-v3.page"."""
    return f"{PROJECT}-{unit}"


def review_queue(unit: str, project: str | None = None) -> str:
    """The LangSmith annotation queue for `unit`'s failures and spot checks, e.g.
    "sgx-workflow-v2-review-v3.page"; `project` names another project's queue (V1's: REVIEWS_FROM)."""
    return f"{project or PROJECT}-review-{unit}"
