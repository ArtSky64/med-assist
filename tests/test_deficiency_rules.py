from decimal import Decimal

import pytest

from medassist.conspect_service import generate_questions
from medassist.deficiency_rules import REFERENCE_RULES
from medassist.insights_service import find_deficiency_rule


@pytest.mark.parametrize(
    ("code", "unit"),
    [
        ("HGB", "г/л"),
        ("FERRITIN", "нг/мл"),
        ("FERRITIN", "мкг/л"),
        ("B12", "пг/мл"),
        ("B12", "пмоль/л"),
        ("VITAMIN_D", "нг/мл"),
        ("VITAMIN_D", "нмоль/л"),
    ],
)
def test_reference_rule_and_question_use_saved_lower_bound(code, unit):
    result = {
        "indicator_code": code, "unit": unit, "is_confirmed_by_user": True,
        "value": Decimal("9"), "ref_min": Decimal("10"), "ref_sex": "F",
    }
    rule = REFERENCE_RULES[code]
    assert find_deficiency_rule(result, {}) == rule
    question, = generate_questions(documents=[], results=[result], medical_events=[])
    assert question.question_text == rule["doctor_question"]
    assert question.reason == rule["explanation"]
    for changes in (
        {"unit": None},
        {"unit": " "},
        {"is_confirmed_by_user": False},
        {"ref_min": None},
        {"ref_min": Decimal("9")},
        {"ref_min": Decimal("8")},
    ):
        assert find_deficiency_rule({**result, **changes}, {}) is None


def test_hgb_rule_requires_the_catalog_unit():
    result = {
        "indicator_code": "HGB", "unit": "г/дл", "is_confirmed_by_user": True,
        "value": Decimal("9"), "ref_min": Decimal("10"),
    }
    assert find_deficiency_rule(result, {}) is None
