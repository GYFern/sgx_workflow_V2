"""Phase 4: pattern discovery -- a minimal version of LangChain's Insights Agent.

1. failures(): records whose combined verdict is fail (the failure count);
2. categorize(): a category from the first failed check, in priority order
   (crashes and structural errors before judgement calls);
3. cluster(): within a category, GPT-5.6-luna groups the judges' reasons
   into named sub-patterns -- "why" a category keeps failing;
4. examples(): the failures in one category, to read and form a fix.
"""

import json
from collections import Counter, defaultdict

from . import config, progress, token_tracker

# Failed metric -> failure category. Earlier entries win when several fail.
CATEGORIES = [
    ("human", "human_flagged"),
    ("run_error", "crashed"),
    ("code.no_error", "crashed"),
    ("code.scorer_error", "scorer_error"),
    ("code.page_matches_pdf", "bad_page_number"),
    ("code.input_garbled", "garbled_input"),
    ("code.report_found", "report_not_found"),
    ("code.fiscal_year_current", "outdated_report"),
    ("code.citations_present", "missing_citations"),
    ("code.citations_resolve", "unresolvable_citation"),
    ("code.assessments_valid", "invalid_assessment"),
    ("code.findings_cited", "uncited_finding"),
    ("code.findings_pages_resolve", "unresolvable_citation"),
    ("code.complete", "incomplete_output"),
    ("code.ocr_numbers", "ocr_misread"),
    ("code.ocr_number_coverage", "ocr_dropped"),
    ("code.ocr_table_number_coverage", "ocr_dropped"),
    ("code.ocr_coverage", "ocr_dropped"),
    ("code.ocr_words", "ocr_garbled"),
    ("code.no_vacuous", "vacuous_fragment"),
    ("code.pe_plausible", "data_anomaly"), ("code.pb_plausible", "data_anomaly"),
    ("code.yield_plausible", "data_anomaly"),
    ("code.yield_consistent", "data_anomaly"), ("code.range_valid", "data_anomaly"),
    ("judge.faithfulness", "unsupported_claim"),
    ("judge.citation_accuracy", "wrong_citation"),
    ("judge.consistency", "contradicts_computed_results"),
    ("judge.answer_relevancy", "off_topic"),
    ("judge.image_faithfulness", "chart_misread"),
    ("judge.scorer_error", "scorer_error"),
]
_ORDER = {metric: (i, cat) for i, (metric, cat) in enumerate(CATEGORIES)}


def failures(recs) -> list:
    """The records whose verdict is a fail (not-scored records are not failures)."""
    return [r for r in recs if r.verdict and r.verdict["pass"] is False]   # None = not scored, not a failure


def categorize(rec) -> str:
    """`rec`'s failure category, from its highest-priority failed metric."""
    return category_of(rec.verdict.get("failed", []))


def category_of(failed_metrics) -> str:
    """The category of the highest-priority failed metric."""
    ranked = sorted((_ORDER.get(m, (len(_ORDER), "other"))) for m in failed_metrics)
    return ranked[0][1] if ranked else "other"


def counts(fails) -> Counter:
    """How many failures there are per (unit, category)."""
    return Counter((r.unit, categorize(r)) for r in fails)


def reasons(rec) -> str:
    """The comments of the metrics that failed -- what the judges said."""
    return " | ".join(f"{m}: {rec.scores.get(m, {}).get('comment', '')}"
                      for m in rec.verdict.get("failed", []) if rec.scores.get(m, {}).get("comment"))


_CLUSTER_PROMPT = """You group failures of an equity-research agent into recurring patterns.
You get numbered failures, each with the judges' reasons. Group failures that share a cause.
Return JSON: {"patterns": [{"name": "<short snake_case name>", "description": "<one sentence: what goes wrong>",
"suggested_fix": "<one sentence: prompt, code or data change to try>", "members": [<failure numbers>]}]}
Every failure belongs to exactly one pattern. Use few patterns (1-5).
If existing pattern names are listed, reuse one whenever a failure fits it; add a new name only for a different cause."""

CLUSTER_BATCH = 60    # failures per GPT-5.6-luna call; bigger categories take several calls
UNASSIGNED = "unassigned"  # the clusterer left the failure out of every pattern


def cluster(fails, min_size: int = 3) -> dict[tuple[str, str], list[dict]]:
    """{(unit, category): [pattern, ...]} for categories with at least
    `min_size` failures. Every failure is clustered: a category is sent in
    batches of CLUSTER_BATCH, and later batches are given the pattern names
    found so far, so patterns with the same name merge across batches. Sets
    each record's `pattern` (UNASSIGNED if the clusterer left it out)."""
    groups = defaultdict(list)
    for r in fails:
        groups[(r.unit, categorize(r))].append(r)
    out = {}
    todo = [(k, m) for k, m in groups.items() if len(m) >= min_size and any(reasons(r) for r in m)]
    for i, (key, members) in enumerate(todo, start=1):
        batches = -(-len(members) // CLUSTER_BATCH)
        progress.say(f"    [{progress.stamp()}] clustering {i}/{len(todo)}: {key[0]} / {key[1]}, "
                     f"{len(members)} failure(s)" + (f" in {batches} batches" if batches > 1 else ""))
        merged: dict[str, dict] = {}
        for r in members:
            r.pattern = ""
        for start in range(0, len(members), CLUSTER_BATCH):
            batch = members[start:start + CLUSTER_BATCH]
            for p in _cluster_batch(key, batch, list(merged)):
                name = str(p.get("name") or "unnamed")
                m = merged.setdefault(name, {"name": name, "description": p.get("description", ""),
                                             "suggested_fix": p.get("suggested_fix", ""), "records": []})
                for i in p.get("members", []):
                    if isinstance(i, int) and 1 <= i <= len(batch) and not batch[i - 1].pattern:
                        batch[i - 1].pattern = name
                        m["records"].append(batch[i - 1])
        for r in members:
            r.pattern = r.pattern or UNASSIGNED
        patterns = []
        for m in merged.values():
            recs = m.pop("records")
            if recs:
                patterns.append({**m, "members": [members.index(r) + 1 for r in recs],
                                 "examples": [r.label() for r in recs[:3]]})
        out[key] = sorted(patterns, key=lambda p: -len(p["members"]))
    return out


def _cluster_batch(key, batch, known: list[str]) -> list[dict]:
    """Ask the judge model to group one batch of failures in category `key` (unit, category)
    into patterns, reusing the `known` pattern names. One paid call. Returns
    [{name, description, suggested_fix, members: [1-based numbers]}, ...]; on error, the
    whole batch as one "clustering_failed" pattern.
    """
    body = "\n\n".join(f"### {i}. {r.label()}\n{reasons(r)[:1500]}" for i, r in enumerate(batch, start=1))
    known_line = f"Existing pattern names: {', '.join(known)}\n\n" if known else ""
    token = token_tracker.context.set({"stage": "eval.patterns", "report": key[0], "question": key[1]})
    try:
        from openai import OpenAI
        resp = token_tracker.logged(OpenAI()).chat.completions.create(
            model=config.JUDGE_MODEL, **config.JUDGE_SAMPLING, response_format={"type": "json_object"},
            messages=[{"role": "system", "content": _CLUSTER_PROMPT},
                      {"role": "user", "content": f"Unit: {key[0]}; category: {key[1]}\n{known_line}{body}"}])
        return json.loads(resp.choices[0].message.content or "{}").get("patterns") or []
    except Exception as e:  # noqa: BLE001 -- the batch is reported as one pattern instead
        return [{"name": "clustering_failed", "description": f"{e.__class__.__name__}: {e}",
                 "members": list(range(1, len(batch) + 1))}]
    finally:
        token_tracker.context.reset(token)


def write_labels(recs, fails, client=None) -> int:
    """Each failed run gets feedback `eval.category` (its fixed category) and
    `eval.pattern` (its sub-pattern, when its category was clustered), so
    LangSmith can filter on them. Earlier labels on these runs are replaced
    first, including on runs that pass now. Returns the runs labelled."""
    from langsmith import Client

    from . import smithdb
    client = client or Client()
    keys = ("eval.category", "eval.pattern")
    # LangSmith requires the project on feedback: without it no labels are written, so the old
    # ones are kept rather than deleted.
    project_id = smithdb.project_id(client, config.PROJECT)
    if not project_id:
        print(f"    couldn't write failure labels: project {config.PROJECT} not found in LangSmith")
        return 0
    ids = [r.run_id for r in recs if r.run_id]
    for fb in smithdb.feedback(client, ids, keys=keys):
        client.delete_feedback(fb.id)
    n = 0
    for r in fails:
        if not r.run_id:
            continue
        # No trace_id: with one, the SDK sends feedback from a background queue that drops
        # writes silently when LangSmith pushes back; without it each write is sent now.
        where = {"session_id": r.project_id or project_id}
        cat = categorize(r)
        try:
            client.create_feedback(r.run_id, key="eval.category", value=cat,
                                   comment=f"{r.unit} failed: {', '.join(r.verdict.get('failed', []))}", **where)
            if r.pattern:
                client.create_feedback(r.run_id, key="eval.pattern", value=r.pattern,
                                       comment=f"{r.unit} / {cat}", **where)
        except Exception as e:  # noqa: BLE001
            print(f"    couldn't write the category for {r.run_id}: {e.__class__.__name__}: {e}")
            continue
        n += 1
    return n


def examples(fails, category: str, unit: str | None = None, n: int = 3) -> list[dict]:
    """The first `n` failures in one category: what went in, what came out,
    what the judges said."""
    picked = [r for r in fails if categorize(r) == category and (unit is None or r.unit == unit)]
    out = []
    for r in picked[:n]:
        out.append({"unit": r.unit, "label": r.label(), "run_id": r.run_id, "workflow_run": r.workflow_run,
                    "failed": r.verdict.get("failed", []), "reasons": reasons(r),
                    "output": json.dumps(r.outputs, ensure_ascii=False)[:800]})
    return out
