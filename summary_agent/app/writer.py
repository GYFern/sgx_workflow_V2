"""Writes one classification run to disk:

    <run_dir>/<method>/<concept>.md        chunks grouped under each question, then "Others"
    <run_dir>/<method>/index.md            chunk counts per question, per concept
    <run_dir>/<method>/classifications.json  one row per chunk, for comparing/evaluating
    <run_dir>/comparison.md                (--method both only) where llm and cross_encoder disagree
"""

import json
from datetime import datetime
from pathlib import Path

from app.chunks import Chunk, Concept
from app.classifiers import Label
from app.config import CLASSIFIER_MODEL, CROSS_ENCODER_MODEL, CROSS_ENCODER_THRESHOLD, OTHERS_ID, OTHERS_LABEL
from app.questions import Question


def _method_label(method: str) -> str:
    """How the classification `method` is named in output headers, with its model (and threshold)."""
    if method == "llm":
        return f"llm ({CLASSIFIER_MODEL})"
    return f"cross_encoder ({CROSS_ENCODER_MODEL}, threshold {CROSS_ENCODER_THRESHOLD})"


def _chunk_heading(c: Chunk) -> str:
    """A markdown heading for chunk `c`: its document and page, linked to the PDF page if it has a link."""
    loc = f"{c.document + ', ' if c.document else ''}page {c.page}"
    return f"### [{loc}]({c.link})" if c.link else f"### {loc}"


def _label_note(label: Label) -> str:
    """An italic note with a label's score and reason ("" if it has neither)."""
    bits = []
    if label.score is not None:
        bits.append(f"score {label.score:.3f}")
    if label.reason:
        bits.append(label.reason)
    return f"_{' · '.join(bits)}_" if bits else ""


def _classes(questions: list[Question]) -> list[tuple[str, str]]:
    """The classes a chunk can be labelled with: (id, text) for each question, plus Others."""
    return [(q.id, q.text) for q in questions] + [(OTHERS_ID, OTHERS_LABEL)]


def write_concept(out_dir: Path, ticker: str, concept: Concept, questions: list[Question], labels: list[Label],
                  method: str, classified_at: datetime, bundle_built: datetime) -> Path:
    """Write one concept's classification to `out_dir` as markdown: each question with the
    chunks labelled under it. Returns the file's path.
    """
    chunk_by_index = {c.index: c for c in concept.chunks}
    lines = [
        f"# {concept.title} — {ticker}",
        "",
        f"_Method: {_method_label(method)} · Classified: {classified_at:%Y-%m-%d %H:%M:%S} · "
        f"Source bundle built: {bundle_built:%Y-%m-%d %H:%M:%S} · {len(concept.chunks)} chunk(s)_",
        "",
    ]
    for qid, qtext in _classes(questions):
        members = [lab for lab in labels if lab.question_id == qid]
        lines += [f"## {qtext}", "", f"_id: {qid} · {len(members)} chunk(s)_", ""]
        if not members:
            lines += ["_No chunks classified here._", ""]
        for lab in members:
            c = chunk_by_index[lab.chunk_index]
            lines.append(_chunk_heading(c))
            note = _label_note(lab)
            if note:
                lines += [note, ""]
            lines += [c.text, ""]

    path = out_dir / f"{concept.path.stem}.md"
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return path


def write_index(out_dir: Path, ticker: str, results: list[tuple[Concept, list[Question], list[Label]]],
                method: str, classified_at: datetime, bundle_built: datetime) -> Path:
    """Write index.md in `out_dir`: for every concept, how many chunks went under each
    question, with links to the concept files. Returns its path.
    """
    lines = [
        f"# {ticker} — chunks by question",
        "",
        f"_Method: {_method_label(method)} · Classified: {classified_at:%Y-%m-%d %H:%M:%S} · "
        f"Source bundle built: {bundle_built:%Y-%m-%d %H:%M:%S}_",
        "",
    ]
    for concept, questions, labels in results:
        lines += [f"## [{concept.title}]({concept.path.stem}.md)", "", "| Question | Chunks |", "|---|---|"]
        for qid, qtext in _classes(questions):
            lines.append(f"| {qtext} | {sum(lab.question_id == qid for lab in labels)} |")
        lines.append("")
    path = out_dir / "index.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def rows(results: list[tuple[Concept, list[Question], list[Label]]]) -> list[dict]:
    """One flat dict per labelled chunk (concept, chunk, document, page, question, score,
    reason, text), for classifications.json and the summariser.
    """
    out = []
    for concept, _, labels in results:
        chunk_by_index = {c.index: c for c in concept.chunks}
        for lab in labels:
            c = chunk_by_index[lab.chunk_index]
            out.append({
                "concept": concept.title, "concept_file": concept.path.name, "chunk_index": lab.chunk_index,
                "document": c.document, "page": c.page, "question_id": lab.question_id,
                "score": lab.score, "best_question_id": lab.best_question_id, "reason": lab.reason,
                # Kept so a run stays self-contained: app/summarise.py reads
                # chunks from here, not from a bundle that may since have
                # been rebuilt.
                "link": c.link, "text": c.text,
            })
    return out


def write_json(out_dir: Path, results) -> Path:
    """Write classifications.json (rows()) in `out_dir`; returns its path."""
    path = out_dir / "classifications.json"
    path.write_text(json.dumps(rows(results), indent=2, ensure_ascii=False), encoding="utf-8")
    return path


_SWEEP_THRESHOLDS = (0.0, 0.0005, 0.001, 0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.3, 0.5)


def write_comparison(run_dir: Path, ticker: str, llm_results, ce_results) -> Path:
    """Where the two methods disagree -- the quickest way to see whether
    CROSS_ENCODER_THRESHOLD is set sensibly (many llm-labelled chunks the
    cross-encoder sent to "others" means it's too high, and vice versa)."""
    llm_rows = {(r["concept_file"], r["chunk_index"]): r for r in rows(llm_results)}
    ce_rows = {(r["concept_file"], r["chunk_index"]): r for r in rows(ce_results)}
    texts = {k: r["text"] for k, r in llm_rows.items()}

    keys = sorted(llm_rows)
    agree = [k for k in keys if llm_rows[k]["question_id"] == ce_rows[k]["question_id"]]
    pct = 100 * len(agree) / len(keys) if keys else 0.0
    lines = [
        f"# {ticker} — llm vs cross_encoder",
        "",
        f"Agreement: **{len(agree)}/{len(keys)} chunks ({pct:.0f}%)** · "
        f"cross_encoder threshold {CROSS_ENCODER_THRESHOLD}",
        "",
        "## Threshold sweep",
        "",
        "What agreement with llm the cross_encoder would get at other thresholds "
        "(replayed from its stored scores -- no re-run needed). Set the best one as "
        "CROSS_ENCODER_THRESHOLD.",
        "",
        "| Threshold | Agreement | cross_encoder → others |",
        "|---|---|---|",
    ]
    for t in _SWEEP_THRESHOLDS:
        replay = {k: (cr["best_question_id"] if cr["score"] is not None and cr["score"] >= t else OTHERS_ID)
                  for k, cr in ce_rows.items()}
        n_agree = sum(replay[k] == llm_rows[k]["question_id"] for k in keys)
        n_others = sum(v == OTHERS_ID for v in replay.values())
        lines.append(f"| {t:g} | {n_agree}/{len(keys)} ({100 * n_agree / max(len(keys), 1):.0f}%) | {n_others} |")
    lines += [
        "",
        f"## Disagreements at threshold {CROSS_ENCODER_THRESHOLD}",
        "",
        "| Concept | Chunk | Page | llm | cross_encoder (score) | Text |",
        "|---|---|---|---|---|---|",
    ]
    for k in keys:
        lr, cr = llm_rows[k], ce_rows[k]
        if lr["question_id"] == cr["question_id"]:
            continue
        snippet = " ".join(texts[k].split())[:90].replace("|", "\\|")
        lines.append(
            f"| {lr['concept']} | {lr['chunk_index']} | {lr['page']} | {lr['question_id']} | "
            f"{cr['question_id']} ({cr['score']:.3f}) | {snippet}… |"
        )
    path = run_dir / "comparison.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path
