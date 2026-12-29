"""Adds the "(Yahoo Finance)" citation the quant call leaves out.

The quant prompt asks for "(Yahoo Finance)" beside every valuation and line-item figure, but the
model sometimes writes none at all (F03.SI, 2026-12-03: 0 in both re-runs). A Yahoo figure in a
sentence that cites a page then reads as if the page stated it. This puts the label in, in code,
and only for figures checked against the data the call was given. Nothing else is changed.

A stretch of text (a sentence, or the part of it up to a page reference) gets one label, after its
last Yahoo figure, if:
- it has no "Yahoo Finance" already;
- it states a figure from the VALUATION / NUMBERS RESULTS that the qualitative context doesn't also
  have (a line item's comment: that line item's own figures);
- every figure in it is one the call was given. A misquoted figure (0.385 for 0.535) leaves the
  whole stretch unlabelled, so a wrong number is never presented as Yahoo's.
"""

import re
from decimal import Decimal

LABEL = "(Yahoo Finance)"

# A page reference in brackets, as the prompt asks for: "(Food Empire_2025_AR.pdf, p. 13; ...)".
_PAGE_REF = re.compile(r"\([^()]*\bpp?\.\s?\d[^()]*\)")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z(\"'“])|\n+")
# "125.28%", "1.1M", "58.6 million", "US$45,090,000", "0.465"; not the 2025 in "FY2025".
_FIGURE = re.compile(r"(?<![\w.,])(?:[A-Z]{0,3}\$)?[-−]?(?P<num>\d[\d,]*(?:\.\d+)?)"
                     r"(?P<unit>\s?%|\s?million\b|M\b)?(?![\w])", re.I)
_LINE_ITEM = re.compile(r"^- \[[^\]]+\] (?P<name>.+?) -- (?P<values>.*)$")
_METRIC_ROW = re.compile(r"^\| (?P<name>[^|]+) \| (?P<value>[^|]+) \|")


def _figures(text: str) -> list[tuple[tuple[Decimal, str], int]]:
    """Each figure in `text` as ((absolute value, "%" / "M" / ""), end position). Plain whole numbers
    (years, "3 of 4") are left out unless written with a comma ("45,090,000")."""
    out = []
    for m in _FIGURE.finditer(text):
        num, unit = m["num"].rstrip(","), (m["unit"] or "").strip().lower()
        if unit or "." in num or "," in num:
            out.append(((Decimal(num.replace(",", "")).normalize(), {"": "", "%": "%"}.get(unit, "M")), m.end()))
    return out


def _keys(text: str) -> set[tuple[Decimal, str]]:
    """The distinct figures in `text`, as _figures() keys them."""
    return {k for k, _ in _figures(text)}


def _norm(name: str) -> str:
    """`name` in lower case, letters and digits only, for matching line-item names."""
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _label(text: str, market: set, given: set) -> str:
    """`text` with LABEL added where the module's rule allows. `market`: the Yahoo figures that earn
    a label; `given`: every figure the text may state. Returns the new text."""
    def stretch(s: str) -> str:
        """One stretch, labelled after its last Yahoo figure if the rule allows."""
        found = _figures(s)
        ends = [end for key, end in found if key in market]
        if not ends or any(key not in given for key, _ in found):
            return s
        at = ends[-1]
        if s[:at].count("(") > s[:at].count(")"):   # inside brackets, "FY2025 (0.722)": label after them
            close = s.find(")", at)
            at = close + 1 if close >= 0 else at
        return f"{s[:at]} {LABEL}{s[at:]}"

    out, start = [], 0
    for end, sep_end in [*((m.start(), m.end()) for m in _SENTENCE_END.finditer(text)), (len(text), len(text))]:
        sentence = text[start:end]
        if "yahoo finance" in sentence.lower():
            out.append(sentence)
        else:
            pos = 0
            for ref in _PAGE_REF.finditer(sentence):
                out += [stretch(sentence[pos:ref.start()]), ref.group(0)]
                pos = ref.end()
            out.append(stretch(sentence[pos:]))
        out.append(text[end:sep_end])
        start = sep_end
    return "".join(out)


def label_quant(out, user_content: str):
    """Add the missing "(Yahoo Finance)" labels to `out`, the quant call's result (analyse._QuantOut),
    using the figures in `user_content`, the text the call was given. Changes `out` in place and
    returns it; returns it unchanged if the results blocks aren't there. No API call."""
    head, found, rest = user_content.partition("--- VALUATION RESULTS")
    results, _, context = rest.partition("--- QUALITATIVE CONTEXT")
    if not found:
        return out
    in_context = _keys(_PAGE_REF.sub(" ", context))
    items: dict[str, tuple[set, set]] = {}   # line item -> (its values, every figure in its block)
    market: set = set()
    name = ""
    for line in results.splitlines():
        if m := _LINE_ITEM.match(line):
            name = _norm(m["name"])
            items[name] = (_keys(m["values"]), _keys(line))
            market |= items[name][0]
        elif name and line.startswith("  "):
            items[name][1].update(_keys(line))
            if line.startswith("  Outliers:"):   # "~-6.51% in the other years": computed from the values
                items[name][0].update(_keys(line.partition(" Notes:")[0]))
                market |= items[name][0]
        elif m := _METRIC_ROW.match(line):
            market |= _keys(m["value"])
    given = _keys(head) | _keys(results) | in_context
    for field in ("valuation_analysis", "numbers_analysis"):
        setattr(out, field, _label(getattr(out, field), market - in_context, given))
    for c in out.category_comments:
        c.comment = _label(c.comment, market - in_context, given)
    for c in out.line_item_comments:
        # A renamed item ("NAV/Share") falls back to every item's figures.
        values, block = items.get(_norm(c.line_item), (market, given))
        c.comment = _label(c.comment, values - in_context, block | in_context)
    return out
