"""Lock in the canonical normalizers so the grade/name/id matching can't drift."""
from app import norm


def test_grade_key_collapses_spellings():
    assert norm.grade_key("K") == "K"
    assert norm.grade_key("KG") == "K"
    assert norm.grade_key("Kinder") == "K"
    assert norm.grade_key("0") == "K"
    assert norm.grade_key("00") == "K"
    assert norm.grade_key("Grade 1") == "1"
    assert norm.grade_key("01") == "1"
    assert norm.grade_key("2") == "2"


def test_roster_name_key_matches_variants():
    k = norm.roster_name_key
    assert k("ABSALON, MILANI") == k("Milani Absalon") == k("Milani A Absalon")


def test_teacher_name_key_keeps_codes_and_order_independent():
    k = norm.teacher_name_key
    assert k("Chatterton, Claudia") == k("Claudia Chatterton")
    assert k("A13") == ("a13",)          # section code preserved (not emptied)
    assert k("A13") != k("B07")


def test_id_key_ignores_leading_zeros():
    assert norm.id_key("0893267") == norm.id_key("893267") == "893267"
