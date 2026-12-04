"""Classify an uploaded data file WITHOUT importing it, so the UI can show a
'we detected: … — N students. Import?' preview before anything is committed.

Reuses the same detectors the real importers use, so detection here and the
actual import can never disagree.
"""
from __future__ import annotations

import csv
import io


def _csv_headers(data: bytes) -> list[str]:
    text = data.decode("utf-8-sig", errors="replace")
    return next(csv.reader(io.StringIO(text)), [])


def _n(students) -> int:
    try:
        return len(students or [])
    except Exception:
        return 0


def classify(data: bytes, filename: str = "") -> dict:
    """Return {kind, label, summary, route, warn}. `route` is how the UI imports
    it: 'excel' -> POST /admin/import/excel; '' -> can't one-click, show guidance.
    """
    if not data:
        return {"kind": "empty", "label": "Empty file", "summary": "", "route": ""}

    # --- Excel / zip-based workbooks (xlsx start with 'PK') --------------------
    if data[:2] == b"PK":
        try:
            from app.fast_k2_import import detect as d_k2, parse_fast_k2
            if d_k2(data):
                p = parse_fast_k2(data)
                return {
                    "kind": "fast_k2", "route": "excel",
                    "label": "FAST K–2 export (achievement level + scale score)",
                    "summary": f"{_n(p.get('students'))} students · "
                               f"{p.get('subject','')} {p.get('period','')}".strip(),
                    "warn": "This file reports a level/score only — it has no "
                            "per-benchmark data, so its standards will NOT appear "
                            "in a PM2 review."}
        except Exception:
            pass
        try:
            from app.fast_import import detect as d_fast, parse_fast_export
            if d_fast(data):
                p = parse_fast_export(data)
                nb = len({it.get("benchmark_code")
                          for s in (p.get("students") or [])
                          for it in (s.get("items") or [])})
                return {
                    "kind": "fast_item", "route": "excel",
                    "label": "FAST item export (per-benchmark results)",
                    "summary": f"{_n(p.get('students'))} students · "
                               f"{p.get('subject','')} {p.get('period','')} · "
                               f"{nb} benchmarks".strip(),
                    "warn": ""}
        except Exception:
            pass
        # A class-list / tracker workbook (the general importer handles it).
        return {"kind": "workbook", "route": "excel",
                "label": "Class list / assessment tracker workbook",
                "summary": "Students and their FAST / i-Ready / Topic scores.",
                "warn": ""}

    # --- CSV exports ----------------------------------------------------------
    headers = _csv_headers(data)
    try:
        from app.roster_import import detect_district_roster
        if detect_district_roster(headers):
            rows = max(0, data.count(b"\n") - 1)
            return {"kind": "roster", "route": "excel",
                    "label": "District roster (Class Lists)",
                    "summary": f"~{rows} student rows", "warn": ""}
    except Exception:
        pass
    try:
        from app.iready_import import detect_iready, parse_iready
        if detect_iready(headers):
            p = parse_iready(data)
            return {"kind": "iready", "route": "excel",
                    "label": "i-Ready diagnostic export",
                    "summary": f"{_n(p.get('students'))} students · "
                               f"{p.get('subject','')} {p.get('period','')}".strip(),
                    "warn": "i-Ready reports by DOMAIN, not standard — it informs "
                            "which domains to emphasize, not specific standards."}
    except Exception:
        pass

    return {
        "kind": "unknown", "route": "",
        "label": "Unrecognized file",
        "summary": "This doesn't match a roster, i-Ready, or FAST export. For a "
                   "topic-test answer key or class results, use the topic-test "
                   "uploader; for the master schedule or staff list, use their "
                   "own upload.",
        "warn": ""}
