"""Golden-file-style tests for packet rendering + QA.

These lock in the fixes that previously reached production: the dict-model 500,
decimals in K-3, data/area graphs not drawing, answers not in their choices, and
the balance T-chart's order of operations. Run with:

    cd apps/api && python -m pytest tests/ -q

(uses the interpreter that has the app's deps installed — python3.13 here).
"""
import re

import app.export_html as E
from app.packet_qa import qa_normalize


def _review(standards):
    return {"format": "review", "grade_level": "3", "topic_code": "PM2 Review",
            "number_max": 1000,
            "domains": [{"name": "Mixed", "strand": "X", "standards": standards}]}


def _labels(html):
    return re.findall(r'aria-label="([^"]+)"', html)


# --- Rendering: every model draws, nothing throws -----------------------------

def test_review_renders_all_models():
    pkt = _review([
        {"code": "MA.3.M.2.1", "description": "time", "suggested_model": "clock",
         "worked": {"problem": "time?", "model": "clock", "hour": 3, "minute": 40,
                    "answer": "3:40", "steps": ["look"]},
         "practice": [{"text": "time?", "model": "clock", "hour": 7, "minute": 15,
                       "choices": ["7:15", "3:35"], "answer": "7:15"}]},
        {"code": "MA.3.FR.1.1", "description": "fractions", "suggested_model": "fraction_circle",
         "worked": {"problem": "shaded?", "model": "fraction_circle", "num": 3, "den": 4,
                    "answer": "3/4", "steps": ["count"]},
         "practice": [{"text": "shaded?", "model": "fraction_circle", "num": 2, "den": 3,
                       "choices": ["1/3", "2/3"], "answer": "2/3"}]},
        {"code": "MA.3.GR.2.2", "description": "area", "suggested_model": "area_grid",
         "worked": {"problem": "area?", "model": "area_grid", "rows": 3, "cols": 5,
                    "answer": "15", "steps": ["count"]},
         "practice": [{"text": "area?", "model": "area_grid", "rows": 4, "cols": 4,
                       "choices": ["12", "16"], "answer": "16"}]},
        {"code": "MA.3.DP.1.1", "description": "data", "suggested_model": "bar_graph",
         "worked": {"problem": "how many more?", "model": "bar_graph", "title": "Fruit",
                    "categories": ["A", "B"], "values": [8, 5], "answer": "3",
                    "steps": ["read"]},
         "practice": [{"text": "most?", "model": "picture_graph", "title": "Sport",
                       "categories": ["S", "B"], "values": [12, 8], "key": 4,
                       "choices": ["S", "B"], "answer": "S"}]},
        {"code": "MA.3.AR.2.2", "description": "true false", "suggested_model": "balance",
         "worked": {"problem": "6 x 4 = 3 x 8?", "model": "balance", "left": "6 × 4",
                    "right": "3 × 8", "answer": "TRUE", "steps": ["24=24"]},
         "practice": [{"text": "12 ÷ 3 = 2 x 2?", "model": "balance", "left": "12 ÷ 3",
                       "right": "2 × 2", "choices": ["TRUE", "FALSE"], "answer": "A"}]},
    ])
    html = E.render_di_packet_html(pkt, for_pdf=True)
    assert len(html) > 1000
    labels = " ".join(_labels(html))
    for needle in ("clock", "fraction", "area grid", "bar graph",
                   "picture graph", "balance each side"):
        assert needle in labels, f"missing a drawn model: {needle}"


def test_dict_model_does_not_crash():
    # The exact regression that 500'd: a dict where a model name belongs.
    pkt = _review([
        {"code": "MA.3.M.2.1", "description": "time", "suggested_model": "clock",
         "worked": {"problem": "t", "model": {"oops": "dict"}, "hour": 3, "minute": 0,
                    "answer": "3:00"},
         "practice": [{"text": "t", "model": {"x": 1}, "hour": 5, "minute": 30,
                       "choices": ["5:30", "6:00"], "answer": "5:30"}]},
    ])
    html = E.render_di_packet_html(pkt, for_pdf=True)  # must not raise
    assert "clock" in " ".join(_labels(html))  # falls back to suggested_model


def test_model_name_coerces_non_string():
    assert E._model_name("clock") == "clock"
    assert E._model_name({"a": 1}) == ""
    assert E._model_name(None) == ""


def test_balance_order_of_operations():
    assert E._eval_side("6 × 4") == 24
    assert E._eval_side("12 ÷ 3") == 4
    assert E._eval_side("24 ÷ 6 + 1") == 5     # × ÷ before + −
    assert E._eval_side("47 - 24") == 23
    assert E._eval_side("[] + 8") is None      # unknown side


# --- QA: the validation layer catches what the renderer shouldn't trust -------

def test_qa_flags_and_fixes():
    pkt = _review([
        {"code": "MA.3.M.1.1",
         "worked": {"problem": "x", "model": {"bad": 1}, "answer": "3"},
         "practice": [
             {"text": "3.25 inches", "model": "ruler", "length": 3.25,
              "choices": ["3 in", "3 1/4 in"], "answer": "3 1/4 in"},
             {"text": "read graph", "model": "bar_graph",
              "choices": ["A", "B"], "answer": "A"},
             {"text": "q", "choices": ["5", "6"], "answer": "7"},
         ]}])
    issues = qa_normalize(pkt, "3")
    kinds = {i["kind"] for i in issues}
    assert "model_not_string" in kinds
    assert "decimal_in_k3" in kinds
    assert "model_missing_fields" in kinds
    assert "answer_not_in_choices" in kinds
    # the dict model was removed (the safe fix)
    assert "model" not in pkt["domains"][0]["standards"][0]["worked"]


def test_qa_clean_packet_is_ok():
    pkt = _review([
        {"code": "MA.3.NSO.1.1",
         "worked": {"problem": "34 ones", "model": "base_ten", "value": 34, "answer": "34"},
         "practice": [{"text": "5 tens 6 ones?", "model": "base_ten", "value": 56,
                       "choices": ["56", "65"], "answer": "56"}]}])
    assert qa_normalize(pkt, "3") == []


def test_condense_keeps_weakest_and_drops_stronger():
    """Condensed (2-day) review: keep only the weakest N standards, preserving
    domain grouping; standards with no score yet rank last (dropped first)."""
    from app.routers.coach._common import _condense_domains
    domains = [
        {"name": "A", "strand": "AR", "standards": [
            {"code": "A1", "weak_pct": 40.0},
            {"code": "A2", "weak_pct": 90.0},
        ]},
        {"name": "B", "strand": "NSO", "standards": [
            {"code": "B1", "weak_pct": 55.0},
            {"code": "B2", "weak_pct": None},   # untested -> dropped first
        ]},
    ]
    out, kept, dropped = _condense_domains(domains, 2)
    codes = [s["code"] for d in out for s in d["standards"]]
    assert kept == 2 and dropped == 2
    assert codes == ["A1", "B1"]              # two weakest, grouping preserved
    assert all(d["standards"] for d in out)   # no empty domains


def test_condense_noop_when_under_cap():
    from app.routers.coach._common import _condense_domains
    domains = [{"name": "A", "strand": "AR",
                "standards": [{"code": "A1", "weak_pct": 10.0}]}]
    out, kept, dropped = _condense_domains(domains, 10)
    assert dropped == 0 and kept == 1 and out == domains


def _k_review_block():
    return {"format": "review", "grade_level": "K", "number_max": 10,
            "coverage": {"topic_test_count": 1, "fast_present": False},
            "domains": [{"name": "AR", "strand": "AR", "standards": [
                {"code": "MA.K.AR.1.3", "description": "make 10",
                 "suggested_model": "ten_frame", "review_tip": "fill",
                 "worked": {"problem": "2 more to 10?", "model": "ten_frame",
                            "value": 2, "steps": ["count"], "answer": "8"},
                 "practice": [
                     {"problem": "4 more to 10?", "model": "ten_frame",
                      "value": 4, "choices": ["5", "6"], "answer": "6"},
                     {"problem": "Is 3 + 4 = 7?", "model": "balance",
                      "left": "3 + 4", "right": "7",
                      "choices": ["TRUE", "FALSE"], "answer": "TRUE"}]}]}]}


def test_k1_review_practice_draws_manipulatives_and_tchart():
    """K/1 review practice problems each show their model (ten-frame, T-chart)."""
    html = E.render_di_packet_html(_k_review_block())
    # worked ten-frame + 2 practice (ten-frame + balance T-chart) = 3 drawings.
    assert html.count("<svg") >= 3


def test_older_grade_review_practice_hides_numbersense_model():
    """Grade 3 keeps 'draw it yourself' — a ten-frame practice item is NOT drawn,
    so the young-only manipulative drawing doesn't leak up a grade."""
    pkt = _k_review_block()
    pkt["grade_level"] = "3"
    html = E.render_di_packet_html(pkt)
    # Only the worked example draws; the balance T-chart still draws (all grades);
    # the ten-frame PRACTICE item does not. So fewer svgs than the K render.
    assert html.count("<svg") < E.render_di_packet_html(_k_review_block()).count("<svg")
