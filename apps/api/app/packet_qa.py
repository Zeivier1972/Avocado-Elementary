"""One validation + normalization pass for a generated packet (DI or PM2 review).

The AI occasionally emits output that breaks the renderer or the grade's math
conventions: a dict where a model name should be a string (crashed the PDF with
'unhashable type'), a decimal in a K-3 problem, a picture model with no fields to
draw, or an answer that isn't one of the choices. Rather than patch each crash
after it ships, every packet passes through `qa_normalize` once right after
generation: it fixes what it safely can (coerce model names) and records
everything else as a structured issue list stored on the packet, so problems are
caught systematically and can be surfaced in the UI.
"""
from __future__ import annotations

import re

from app.models_svg import PICTURE_MODELS, has_fields

# A decimal like 3.25 in student-visible text (not a version string or a range).
_DECIMAL = re.compile(r"(?<!\d)\d+\.\d+")
_GRADES_NO_DECIMALS = {"PK", "K", "1", "2", "3"}
# Picture models whose problem can't be drawn without structured fields.
_NEEDS_FIELDS = PICTURE_MODELS


def iter_items(content: dict):
    """Yield (slot, item_dict) for every problem in a packet, DI or review."""
    if not isinstance(content, dict):
        return
    if content.get("format") == "review":
        for d in content.get("domains") or []:
            for s in (d.get("standards") or []):
                w = s.get("worked")
                if isinstance(w, dict):
                    yield "worked", w
                for p in (s.get("practice") or []):
                    if isinstance(p, dict):
                        yield "practice", p
        return
    for t in content.get("tiers") or []:
        for day in (t.get("days") or []):
            for key in ("watch_it", "try_it", "exit_ticket", "exit_slip"):
                it = day.get(key)
                if isinstance(it, dict):
                    yield key, it
            for p in (day.get("on_your_own") or []):
                if isinstance(p, dict):
                    yield "on_your_own", p
        for p in (t.get("opm") or []):
            if isinstance(p, dict):
                yield "opm", p
    for cl in content.get("target_the_misses") or []:
        for p in (cl.get("fix_samples") or []):
            if isinstance(p, dict):
                yield "fix_sample", p


def _visible_strings(item: dict):
    """The student-facing strings of a problem (where a decimal would show)."""
    out = []
    for k in ("text", "problem", "statement", "answer"):
        v = item.get(k)
        if isinstance(v, str):
            out.append(v)
    for c in item.get("choices") or []:
        if isinstance(c, str):
            out.append(c)
    for st in item.get("steps") or []:
        if isinstance(st, str):
            out.append(st)
    return out


def qa_normalize(content: dict, grade: str = "") -> list[dict]:
    """Normalize a packet in place and return a list of issues found.

    FIXES (safe, deterministic):
      - a "model" that is not a string is removed (prevents the render crash).
    FLAGS (reported, not rewritten — the text's meaning must be preserved):
      - a decimal in a K-3 problem (should be a fraction / mixed number);
      - a picture model (clock, graph, area…) with no fields to draw;
      - a multiple-choice answer that is not one of the choices.
    """
    issues: list[dict] = []
    g = (grade or "").strip().upper()
    for slot, item in iter_items(content):
        # Fix: non-string model name (the dict-model crash class).
        m = item.get("model")
        if m is not None and not isinstance(m, str):
            item.pop("model", None)
            issues.append({"slot": slot, "kind": "model_not_string",
                           "detail": "a non-text model was removed"})
            m = None
        # Flag: decimals where this grade uses fractions.
        if g in _GRADES_NO_DECIMALS:
            for s in _visible_strings(item):
                if _DECIMAL.search(s):
                    issues.append({"slot": slot, "kind": "decimal_in_k3",
                                   "detail": _DECIMAL.search(s).group(0)})
                    break
        # Flag: a picture model with nothing to draw.
        if isinstance(m, str) and m in _NEEDS_FIELDS and not has_fields(m, item):
            issues.append({"slot": slot, "kind": "model_missing_fields",
                           "detail": f"{m} has no fields to draw"})
        # Flag: answer not among the choices (letter keys A-H are fine).
        ch = item.get("choices")
        ans = item.get("answer")
        if isinstance(ch, list) and ch and ans is not None:
            a = str(ans).strip()
            letters = "ABCDEFGH"[: len(ch)]
            if not (len(a) == 1 and a.upper() in letters) and \
               not any(str(c).strip() == a for c in ch):
                issues.append({"slot": slot, "kind": "answer_not_in_choices",
                               "detail": a[:40]})
    return issues
