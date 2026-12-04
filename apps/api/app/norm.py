"""Canonical normalizers for the stringly-typed fields that cause silent matching
bugs — grade, student id and name. Several copies of these helpers had drifted
across routers (two different grade normalizers; name/id keys duplicated in
coach.py and admin.py), which is exactly how a class quietly gets dropped from a
report. These are the single source of truth; the router helpers delegate here.
"""
from __future__ import annotations

import re


def grade_key(g) -> str:
    """Normalize a grade so all the ways it gets written collapse to one key:
    'K' / 'KG' / 'Kinder' / '0' / '00' -> 'K'; '01' / 'Grade 1' / '1' -> '1'."""
    s = re.sub(r"[^0-9A-Z]", "", str(g or "").strip().upper().replace("GRADE", ""))
    if s.startswith("K") or s in ("0", "00"):
        return "K"
    return s.lstrip("0") or s


def grade_label(g) -> str:
    """A human grade label from any grade spelling."""
    k = grade_key(g)
    return "Kindergarten" if k == "K" else f"Grade {k}"


def id_key(v) -> str:
    """Compare student ids ignoring leading zeros, so a results id '0893267'
    matches a roster id '893267' (and vice versa)."""
    v = str(v or "").strip()
    return v.lstrip("0") or v


def roster_name_key(name) -> str:
    """Order- and punctuation-insensitive key for matching a STUDENT name to the
    roster: lowercase, letters only, drop single-letter middle initials, sort the
    tokens — so 'ABSALON, MILANI', 'Milani Absalon' and 'Milani A Absalon' match."""
    toks = [t for t in re.sub(r"[^a-z ]", " ", str(name or "").lower()).split()
            if len(t) > 1]
    return " ".join(sorted(toks))


def teacher_name_key(name) -> tuple:
    """Order-independent key for a TEACHER name ('Chatterton Claudia' ==
    'Claudia, Chatterton'). Unlike roster_name_key it keeps section codes (e.g.
    'A13') and initials — teacher labels are matched to the schedule as-is."""
    return tuple(sorted(t for t in re.split(r"[\s,]+", str(name or "").lower()) if t))
