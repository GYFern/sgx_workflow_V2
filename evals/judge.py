"""Phase 3, layer 2: LLM-as-a-judge (GPT-5.6-luna) on every record.

DeepEval metrics where one exists:
- FaithfulnessMetric: is every claim in the output supported by the
  context it was written from? (summary answers, analyst calls, V3 pages)
- AnswerRelevancyMetric: does a summary answer address its question?
- GEval "consistency": does the analyst's interpretation agree with the
  pass/fail results computed in code and the decided verdict?

A custom judge where DeepEval has none:
- citation accuracy: for each footnoted claim in a summary answer, does the
  page it cites support it?

Each returns (score, reason, info). The reasons feed pattern discovery
(Phase 4).

Every judge call is its own LangSmith run (name "judge.<metric>", tags
"eval-judge" and the metric) in the project being evaluated. It shows the
judge's working -- for faithfulness the claims found in the output, the
facts found in the context and the verdict on each claim -- and, under it,
each GPT-5.6-luna call with its prompt, tokens and cost. `info` carries that
run's id and a short summary, which score.py attaches to the feedback so the
score in LangSmith links to the judge run.
"""

import json
import threading

from . import config, records, token_tracker

Result = tuple  # (score 0-1 | None, reason, info dict)


def _traced_openai():
    """An OpenAI client whose calls appear as LLM runs (prompt, tokens, cost)
    and are logged to evals/data/token_usage.xlsx."""
    from langsmith.wrappers import wrap_openai
    from openai import OpenAI
    return token_tracker.logged(wrap_openai(OpenAI()))


def _judge_model():
    """DeepEval's GPT model, sending its calls through the traced client.
    Still a native model to DeepEval, so it keeps estimating the cost."""
    from deepeval.models import GPTModel
    from langsmith.wrappers import wrap_openai

    class TracedGPT(GPTModel):
        def load_model(self, async_mode: bool = False):
            """DeepEval's OpenAI client, traced to LangSmith and token-logged."""
            return token_tracker.logged(wrap_openai(super().load_model(async_mode)))

    effort = {"reasoning_effort": config.JUDGE_REASONING_EFFORT} if config.JUDGE_REASONING_EFFORT else {}
    return TracedGPT(model=config.JUDGE_MODEL, generation_kwargs=effort)


# Added to DeepEval's faithfulness verdict prompt when config.FAITHFULNESS_RULES == "wording". Its own
# rules call a claim "no" only on a DIRECT contradiction, so an overgeneralisation ("exclusively" for
# "primarily", FCT AR 2025 summary) or an overstated restriction (p. 116) was "borderline", which
# counts as faithful: gpt-5.6-luna spotted both and still scored them 1.0.
WORDING_RULE = """
Overgeneralisation and wording are 'no', not 'borderline'. Use 'no' when the claim says more,
more broadly, more strongly or more certainly than the retrieval context does:
- it drops or strengthens a qualifier the context gives: 'mainly'/'primarily'/'most' -> 'exclusively',
  'only', 'all' or 'entirely'; 'may'/'plans to'/'expected to' -> 'will'; 'some' -> 'most';
- it widens a statement or figure to a larger scope than the context gives it: one segment, property,
  period, condition or counterparty -> the whole company, group or every case;
- it swaps the context's term for one with a different meaning or strength: 'declined' -> 'collapsed',
  'net property income' -> 'gross revenue';
- a count, number, date, unit or label in it differs from the context (e.g. five rows where the
  context shows six).
Keep 'borderline' for a claim the context simply doesn't mention (a detail it neither states nor
contradicts). Rewording that keeps the meaning and strength exactly is 'yes'.
""".strip()


def _faithfulness_template():
    """DeepEval's faithfulness template, with WORDING_RULE added to its verdict prompt when
    config.FAITHFULNESS_RULES is "wording"; otherwise DeepEval's own (None: the metric's default)."""
    if config.FAITHFULNESS_RULES != "wording":
        return None
    import inspect
    from deepeval.metrics import FaithfulnessMetric
    base = inspect.signature(FaithfulnessMetric.__init__).parameters["evaluation_template"].default
    anchor = "\n**\n\nRetrieval Contexts:"

    class WordingTemplate(base):
        @staticmethod
        def generate_verdicts(**kwargs) -> str:
            """DeepEval's verdict prompt with WORDING_RULE just before the context."""
            prompt = base.generate_verdicts(**kwargs)
            if anchor not in prompt:   # DeepEval changed its prompt: add the rule at the end instead
                return f"{prompt}\n\n{WORDING_RULE}"
            return prompt.replace(anchor, f"\n{WORDING_RULE}\n{anchor}", 1)

    return WordingTemplate


def _cost(m) -> float | None:
    """A DeepEval metric's estimated cost in USD after measure() (None if it has none)."""
    cost = getattr(m, "evaluation_cost", None)
    return round(cost, 6) if cost is not None else None


def _verdicts(items, verdicts, label: str) -> list[dict]:
    """Pair each of `items` (claims or statements) with DeepEval's verdict and reason on it:
    [{label: item, "verdict": "yes"|"no"|"idk", "reason"}, ...].
    """
    def plain(verdict):  # DeepEval's verdicts are enums ("yes" / "no" / "idk")
        """The verdict as plain text (DeepEval returns enums)."""
        return getattr(verdict, "value", verdict)
    return [{label: item, "verdict": plain(getattr(v, "verdict", None)), "reason": getattr(v, "reason", None)}
            for item, v in zip(items, verdicts)]


def _test_case(question: str, answer: str, contexts: list[str]):
    """A DeepEval test case: the question, the answer to judge and its non-empty contexts."""
    from deepeval.test_case import LLMTestCase
    return LLMTestCase(input=question or "-", actual_output=answer, retrieval_context=[c for c in contexts if c])


def faithfulness(question: str, answer: str, contexts: list[str]) -> tuple:
    """(score, reason, details, cost). Score = claims not contradicted / all claims ("borderline"
    counts as faithful). The verdict rules follow config.FAITHFULNESS_RULES (_faithfulness_template)."""
    from deepeval.metrics import FaithfulnessMetric
    if not answer.strip() or not any(c.strip() for c in contexts):
        return None, "nothing to judge", {}, None
    template = _faithfulness_template()
    m = FaithfulnessMetric(threshold=config.FAITHFULNESS_MIN, model=_judge_model(),
                           include_reason=True, async_mode=False,
                           **({"evaluation_template": template} if template else {}))
    m.measure(_test_case(question, answer, contexts), _show_indicator=False)  # no spinner lines in evals.log
    claims = _verdicts(m.claims or [], m.verdicts or [], "claim")
    details = {"metric": "DeepEval FaithfulnessMetric", "claims": claims, "facts_in_context": m.truths or [],
               "not_supported": [c for c in claims if str(c["verdict"]).lower() == "no"]}
    return m.score, m.reason or "", details, _cost(m)


def answer_relevancy(question: str, answer: str) -> tuple:
    """(score, reason, details, cost). Score = relevant statements / all statements."""
    from deepeval.metrics import AnswerRelevancyMetric
    if not answer.strip():
        return None, "nothing to judge", {}, None
    m = AnswerRelevancyMetric(threshold=config.THRESHOLDS["judge.answer_relevancy"], model=_judge_model(),
                              include_reason=True, async_mode=False)
    m.measure(_test_case(question, answer, []), _show_indicator=False)
    statements = _verdicts(m.statements or [], m.verdicts or [], "statement")
    details = {"metric": "DeepEval AnswerRelevancyMetric", "statements": statements,
               "not_relevant": [s for s in statements if str(s["verdict"]).lower() == "no"]}
    return m.score, m.reason or "", details, _cost(m)


_CONSISTENCY = {
    "quant": ("The output interprets valuation and financial-number results. The input contains results COMPUTED "
              "IN CODE (pass/fail per criterion, bands, trends, outlier flags). Judge whether the output agrees "
              "with every computed result: it must never call a failed check met, a met check failed, a band "
              "different from the one given, or a trend different from the one computed."),
    "verdict": ("The output explains an investment verdict. The input states the DECIDED VERDICT and each "
                "pillar's MET / NOT MET status. Judge whether the explanation is consistent with that verdict "
                "and those statuses, and never argues for a different verdict or misstates a pillar's status."),
}


def consistency(kind: str, user_content: str, answer: str) -> tuple:
    """G-Eval rubric: the analyst's prose vs the results computed in code.
    (score, reason, details, cost)."""
    from deepeval.metrics import GEval
    from deepeval.test_case import LLMTestCase, SingleTurnParams
    if kind not in _CONSISTENCY or not answer.strip():
        return None, "not applicable", {}, None
    m = GEval(name="Consistency with computed results", criteria=_CONSISTENCY[kind],
              evaluation_params=[SingleTurnParams.INPUT, SingleTurnParams.ACTUAL_OUTPUT],
              model=_judge_model(), threshold=config.THRESHOLDS["judge.consistency"], async_mode=False)
    m.measure(LLMTestCase(input=user_content, actual_output=answer), _show_indicator=False)
    details = {"metric": "DeepEval GEval", "criteria": _CONSISTENCY[kind],
               "evaluation_steps": list(m.evaluation_steps or [])}
    return m.score, m.reason or "", details, _cost(m)


_CITATION_PROMPT = """You check citations in an equity-research summary.
For each numbered claim you get the claim and the full text of the source page(s) it cites.
A claim is SUPPORTED if every fact in it (figures, names, dates, direction of change) is stated in,
or directly follows from, the cited text. Wording may differ. A claim with a fact the cited text
doesn't contain is NOT supported, even if it may be true.
Return JSON: {"verdicts": [{"id": <claim id>, "supported": true|false, "reason": "<short reason>"}]}"""

# The analyst never sees report pages: its evidence is the summary report, whose sentences carry the
# page references it copies. So its "cited text" is the evidence sentences tagged with that page.
_ANALYST_CITATION_PROMPT = _CITATION_PROMPT.replace(
    "You check citations in an equity-research summary.\n"
    "For each numbered claim you get the claim and the full text of the source page(s) it cites.",
    "You check citations in an equity analyst's write-up.\n"
    "For each numbered claim you get the claim and the evidence it cites: the sentences of the analyst's\n"
    "evidence that are tagged with the cited page(s). If none are given, the cited page is not in the evidence."
).replace(
    "Return JSON:",
    # The analyst is asked to interpret the evidence against the guidelines, so a cited sentence can mix
    # a fact with its judgement of it. Only the fact has to come from the cited page.
    "The analyst is meant to interpret the evidence, so judge only the FACTS in a claim: figures, names,\n"
    "dates, events and the direction of change. Its own judgements (e.g. \"strong alignment with\n"
    "shareholders\", \"modest\", \"a small fraction of profit\", \"desirable\") are reasoning, not citations,\n"
    "and never make a claim unsupported. A judgement that asserts a new fact (\"pay fell\", \"no insider\n"
    "sold\") is a fact and must be supported.\n"
    # The analyst cites figures from market data "(Yahoo Finance)" and the cause of an outlier with a
    # page, in one sentence (FCT AR 2025: "FY2024 at 0.211 ... (Yahoo Finance), in line with the AEI
    # works at Tampines 1 (p. 8)"). Only the page-cited facts can be checked against the evidence.
    "Figures the claim attributes to \"(Yahoo Finance)\" come from market data, not the cited pages: don't\n"
    "require them in the evidence. Judge the rest of the claim against the cited pages as usual.\n"
    "Return JSON:")
assert _ANALYST_CITATION_PROMPT.count("judge only the FACTS") == 1 and "equity analyst's write-up" in _ANALYST_CITATION_PROMPT


_ELSEWHERE_PROMPT = """Some claims in an equity-research summary are not supported by the pages they cite.
For each claim you get the claim, the pages it cites and why the judge found it unsupported. Then you get the
other pages its writer was given. For each claim, list the pages among these that state the fact the cited
pages are missing. List none if no page states it (the claim may then be invented).
Return JSON: {"claims": [{"id": <claim id>, "pages": ["<page label exactly as given>", ...]}]}"""


def _supported_elsewhere(bad: list[dict], pages: dict[str, str]) -> tuple[dict[str, list[str]], object]:
    """For each unsupported claim, the pages the writer was given but didn't cite that state the
    missing fact: ({claim id: [page label]}, usage). One call, made only when a claim fails."""
    claims = "\n\n".join(f"### Claim {b['id']}\n{b['claim']}\nCites: {', '.join(b['cited']) or '(none)'}\n"
                          f"Judge: {b['reason']}" for b in bad)
    given = "\n\n".join(f"### {label}\n{text}" for label, text in pages.items())
    resp = _traced_openai().chat.completions.create(
        model=config.JUDGE_MODEL, **config.JUDGE_SAMPLING, response_format={"type": "json_object"},
        messages=[{"role": "system", "content": _ELSEWHERE_PROMPT},
                  {"role": "user", "content": f"{claims}\n\n## Pages given\n\n{given}"}])
    found = json.loads(resp.choices[0].message.content or "{}").get("claims") or []
    cited = {str(b["id"]): set(b["cited"]) for b in bad}
    # Only real page labels, and not pages the claim already cites.
    out = {str(f.get("id")): [p for p in f.get("pages") or []
                              if p in pages and p not in cited.get(str(f.get("id")), set())]
           for f in found}
    return out, resp.usage


def citation_accuracy(claims: list[dict], prompt: str = _CITATION_PROMPT, pages: dict[str, str] | None = None) -> tuple:
    """Share of cited claims whose cited source supports them: the cited pages
    (summary) or the evidence sentences tagged with the cited pages (analyst).
    With `pages` (every page the summariser was given), a failed claim's reason
    also names the uncited pages that state its missing fact.
    (score, reason, details, cost)."""
    claims = [c for c in claims if c["claim"]]
    if not claims:
        return None, "no cited claims", {}, None
    body = "\n\n".join(f"### Claim {i}\n{c['claim']}\n--- cited text ---\n" + ("\n---\n".join(c["cited_texts"]) or "(none)")
                       for i, c in enumerate(claims, start=1))
    resp = _traced_openai().chat.completions.create(
        model=config.JUDGE_MODEL, **config.JUDGE_SAMPLING, response_format={"type": "json_object"},
        messages=[{"role": "system", "content": prompt}, {"role": "user", "content": body}])
    verdicts = json.loads(resp.choices[0].message.content or "{}").get("verdicts") or []
    if not verdicts:
        return None, "judge returned no verdicts", {}, None
    bad = [v for v in verdicts if not v.get("supported")]
    score = 1 - len(bad) / len(verdicts)
    by_id = {str(v.get("id")): v for v in verdicts}
    checked = [{"claim": c["claim"], **({"cited": c["cited"]} if c.get("cited") else {}),
                "supported": by_id.get(str(i), {}).get("supported"),
                "reason": by_id.get(str(i), {}).get("reason")} for i, c in enumerate(claims, start=1)]
    usages, elsewhere = [resp.usage], {}
    if bad and pages:
        failed = [{"id": i, "cited": [], **c} for i, c in enumerate(checked, start=1) if c["supported"] is False]
        elsewhere, usage2 = _supported_elsewhere(failed, pages)
        usages.append(usage2)
        for i, c in enumerate(checked, start=1):
            if c["supported"] is False:
                c["supported_by_uncited"] = elsewhere.get(str(i), [])

    def note(v) -> str:
        """A failed claim's reason, plus (summaries) the uncited pages that state its missing fact."""
        if not pages:
            return v.get("reason", "")
        found = elsewhere.get(str(v.get("id")), [])
        tail = f"stated on uncited {'; '.join(found)}" if found else "no other page given states it"
        return f"{v.get('reason', '')} ({tail})"

    reason = "; ".join(f"claim {v.get('id')}: {note(v)}" for v in bad[:5])
    cost = sum(_judge_model().calculate_cost(u.prompt_tokens, u.completion_tokens, 0) for u in usages if u) \
        if any(usages) else None
    details = {"metric": "custom citation judge (evals/judge.py)", "claims": checked,
               "not_supported": [c for c in checked if c["supported"] is False]}
    return round(score, 3), reason, details, (round(cost, 6) if cost is not None else None)


_IMAGE_PROMPT = """You check a description of an image from a company's annual report against the image itself.
List every factual statement the description makes about the image: each number with what it measures, each
label, category, year and unit, and each comparison or trend. Give each statement one verdict:
- "supported": the image clearly shows it.
- "contradicted": the image shows something different (a wrong number, label, year, unit or direction).
- "not visible": the image doesn't show it (an invented or assumed detail), or it is too small to read.
- "unscaled estimate": an estimated value (see below) on a chart with no axis scale or gridlines to read it
  against, so it can be neither confirmed nor refuted.
Judge only by what the image shows; outside knowledge doesn't count.
Printed values (data labels, table cells, axis labels) must match exactly. An ESTIMATED value is one the
description hedges ("approximately", "about", "around", "roughly", "~") for a point that has no printed label,
read off the chart's position. Judge it against the axis scale or gridlines: "supported" if the point sits
within about 5% of the axis range of the estimate, "contradicted" only if it is clearly somewhere else. Never
call an estimate "not visible" just because no label prints that number.
Return JSON: {"statements": [{"statement": "<short>", "verdict": "supported|contradicted|not visible|unscaled estimate",
"reason": "<short>"}]}"""
# Unlabelled chart points that the description reads off the axis ("FY24 is approximately 14.0") used to be
# called "not visible", since no label prints that number: false fails (FCT AR 2025 p. 30, shopper traffic).
UNSCALED = "unscaled estimate"

_image_budget = {"left": config.MAX_IMAGES}
_image_budget_lock = threading.Lock()


def image_faithfulness(image_b64: str, description: str) -> tuple:
    """GPT-5.6-luna looks at the image (high detail, so chart values are
    legible) and checks every statement in V3's description of it. Estimated values read off a chart
    are judged against its axis; estimates on a chart with no scale ("unscaled estimate") aren't counted.
    Score = supported statements / statements counted; None if none are counted.
    Paid: one GPT-5.6-luna vision call. (score, reason, details, cost)."""
    mime = "image/png" if image_b64.startswith("iVBOR") else "image/jpeg"
    resp = _traced_openai().chat.completions.create(
        model=config.JUDGE_MODEL, **config.JUDGE_SAMPLING, response_format={"type": "json_object"},
        messages=[{"role": "system", "content": _IMAGE_PROMPT},
                  {"role": "user", "content": [
                      {"type": "text", "text": f"DESCRIPTION:\n{description}"},
                      {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{image_b64}", "detail": "high"}}]}])
    all_statements = json.loads(resp.choices[0].message.content or "{}").get("statements") or []
    usage = resp.usage
    cost = _judge_model().calculate_cost(usage.prompt_tokens, usage.completion_tokens, 0) if usage else None
    cost = round(cost, 6) if cost is not None else None
    # Estimates on a chart with no scale can't be checked either way: left out of the score.
    unscaled = [s for s in all_statements if str(s.get("verdict", "")).lower() == UNSCALED]
    statements = [s for s in all_statements if s not in unscaled]
    if not statements:
        why = (f"only estimates on a chart with no scale ({len(unscaled)})" if unscaled
               else "judge found no statements to check")
        return None, why, {}, cost
    bad = [s for s in statements if str(s.get("verdict", "")).lower() != "supported"]
    details = {"metric": "custom image judge (evals/judge.py)", "statements": all_statements, "not_supported": bad,
               "unscaled_estimates": unscaled}
    reason = "; ".join(f"{s.get('statement', '')} -- {s.get('verdict')}: {s.get('reason', '')}" for s in bad[:5])
    if unscaled:
        reason = (reason + "; " if reason else "") + f"{len(unscaled)} estimates on a chart with no scale not counted"
    return round(1 - len(bad) / len(statements), 3), reason, details, cost


def _judge_image(rec) -> Result:
    """Skip what there's nothing to check in (no vision call, no cost), then
    spend at most config.MAX_IMAGES judge calls per loop."""
    v = records.image_view(rec)
    if v["kind"] != "described":
        return None, f"not judged: {v['kind']} image (V3 gave its fixed answer)", {}
    if not v["image_b64"]:
        return None, "not judged: image no longer in V3's OCR cache", {}
    with _image_budget_lock:
        if _image_budget["left"] <= 0:
            return None, f"not judged: over the {config.MAX_IMAGES}-image limit per loop (EVAL_MAX_IMAGES)", {}
        _image_budget["left"] -= 1
    return _judge(rec, "judge.image_faithfulness", image_faithfulness,
                  {"description": v["description"], "page_number": v["page_number"], "image_id": v["image_id"]},
                  v["image_b64"], v["description"])


def _judge(rec, key: str, fn, inputs: dict, *args) -> Result:
    """Run one judge metric as its own LangSmith run; returns (score, reason, info)."""
    from langsmith.run_helpers import trace
    meta = {"scored_run_id": rec.run_id, "unit": rec.unit, "ticker": rec.ticker,
            "workflow_run_id": rec.workflow_run, "judge_model": config.JUDGE_MODEL,
            "threshold": config.THRESHOLDS.get(key)}
    token = token_tracker.context.set({"stage": key, "report": rec.unit, "question": rec.label()})
    try:
        with trace(key, run_type="chain", inputs=inputs, tags=["eval-judge", key], metadata=meta,
                   project_name=config.PROJECT) as rt:
            score, reason, details, cost = fn(*args)
            rt.end(outputs={"score": score, "reason": reason, **details, "deepeval_cost_usd": cost})
    finally:
        token_tracker.context.reset(token)
    summary = {k: v for k, v in details.items() if k.startswith("not_")}
    info = {"judge_run_id": str(rt.id),
            "source_info": {"judge_model": config.JUDGE_MODEL, "metric": details.get("metric", key),
                            "threshold": meta["threshold"], "cost_usd": cost, **summary}}
    return score, reason, info


def run(rec) -> dict[str, Result]:
    """Every judge metric that applies to this record's unit."""
    out: dict[str, Result] = {}
    if rec.unit == "summary.answer":
        v = records.summary_view(rec)
        if v["no_evidence"] or v["error"]:
            return out
        out["judge.faithfulness"] = _judge(rec, "judge.faithfulness", faithfulness, _io(v),
                                           v["question"], v["answer"], v["contexts"])
        out["judge.answer_relevancy"] = _judge(rec, "judge.answer_relevancy", answer_relevancy,
                                               {"question": v["question"], "answer": v["answer"]},
                                               v["question"], v["answer"])
        out["judge.citation_accuracy"] = _judge(rec, "judge.citation_accuracy", citation_accuracy,
                                                {"claims": v["claims"]}, v["claims"], _CITATION_PROMPT, v["pages"])
    elif rec.unit == "analyst.call":
        v = records.analyst_view(rec)
        out["judge.faithfulness"] = _judge(rec, "judge.faithfulness", faithfulness, _io(v),
                                           v["question"], v["answer"], v["contexts"])
        if v["kind"] in _CONSISTENCY:
            user_content = rec.inputs.get("user_content", "")
            out["judge.consistency"] = _judge(rec, "judge.consistency", consistency,
                                              {"kind": v["kind"], "input": user_content, "answer": v["answer"]},
                                              v["kind"], user_content, v["answer"])
        if v["claims"]:   # any call that cites pages: management and business findings, sometimes quant
            out["judge.citation_accuracy"] = _judge(rec, "judge.citation_accuracy", citation_accuracy,
                                                    {"claims": v["claims"]}, v["claims"], _ANALYST_CITATION_PROMPT)
    elif rec.unit == "v3.image":
        out["judge.image_faithfulness"] = _judge_image(rec)
    elif rec.unit == "v3.page":
        v = records.page_view(rec)
        if v["concepts"]:
            out["judge.faithfulness"] = _judge(rec, "judge.faithfulness", faithfulness, _io(v),
                                               v["question"], v["answer"], v["contexts"])
    return out


def citation_only(rec) -> dict[str, Result]:
    """judge.citation_accuracy alone, as run() judges it, for a summary answer or analyst call
    (score.rejudge_citations, after a change to how claims are cut); {} when it has nothing to judge."""
    if rec.unit == "summary.answer":
        v = records.summary_view(rec)
        if v["no_evidence"] or v["error"]:
            return {}
        return {"judge.citation_accuracy": _judge(rec, "judge.citation_accuracy", citation_accuracy,
                                                  {"claims": v["claims"]}, v["claims"], _CITATION_PROMPT, v["pages"])}
    if rec.unit == "analyst.call":
        v = records.analyst_view(rec)
        if not v["claims"]:
            return {}
        return {"judge.citation_accuracy": _judge(rec, "judge.citation_accuracy", citation_accuracy,
                                                  {"claims": v["claims"]}, v["claims"], _ANALYST_CITATION_PROMPT)}
    return {}


def _io(v: dict) -> dict:
    """The judge run's inputs shown in LangSmith: question, answer and context."""
    return {"question": v["question"], "answer": v["answer"], "context": v["contexts"]}
