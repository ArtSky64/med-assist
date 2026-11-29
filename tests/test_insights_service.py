from decimal import Decimal

import pytest

from medassist.deficiency_rules import REFERENCE_RULES
from medassist.insights_service import find_deficiency_rule, get_deviation


@pytest.mark.parametrize(
    ("value", "lower", "upper", "expected"),
    [
        ("9", "10", "20", "below"),
        ("21", "10", "20", "above"),
        ("15", "10", "20", "in_range"),
        ("10", "10", "20", "in_range"),
        ("20", "10", "20", "in_range"),
        ("9", "10", None, "below"),
        ("10", "10", None, "in_range"),
        ("21", None, "20", "above"),
        ("20", None, "20", "in_range"),
        ("1", None, "0", "above"),
        ("15", None, None, "unknown"),
        (None, "10", "20", "unknown"),
        ("15", "20", "10", "unknown"),
        ("NaN", "10", "20", "unknown"),
        ("15", "10", "Infinity", "unknown"),
    ],
)
def test_get_deviation(value, lower, upper, expected):
    result = {
        field: Decimal(number) if number is not None else None
        for field, number in {"value": value, "ref_min": lower, "ref_max": upper}.items()
    }
    assert get_deviation({**result, "unit": "г/л", "is_confirmed_by_user": True}) == expected
    assert get_deviation({**result, "unit": "г/л", "is_confirmed_by_user": False}) == "unknown"


@pytest.mark.parametrize(
    ("ref_sex", "lower", "upper", "expected"),
    [
        (None, None, None, "unknown"),
        ("M", Decimal("20"), Decimal("40"), "below"),
        ("F", Decimal("10"), Decimal("30"), "in_range"),
    ],
)
def test_get_deviation_uses_only_saved_reference_bounds(ref_sex, lower, upper, expected):
    result = {
        "is_confirmed_by_user": True,
        "value": Decimal("15"),
        "unit": "г/л",
        "ref_min": lower,
        "ref_max": upper,
        "ref_sex": ref_sex,
        "ref_text": "М: 20–40 | Ж: 10–30",
    }
    assert get_deviation(result) == expected


def test_find_deficiency_rule_supports_parser_aliases():
    result = {
        "indicator_code": "HEMOGLOBIN", "unit": "г/л", "is_confirmed_by_user": True,
        "value": Decimal("9"), "ref_min": Decimal("10"),
    }
    assert find_deficiency_rule(result, {}) == REFERENCE_RULES["HGB"]


@pytest.mark.parametrize("unit", [None, "", " "])
def test_get_deviation_does_not_require_unit(unit):
    result = {
        "is_confirmed_by_user": True,
        "value": Decimal("9"),
        "unit": unit,
        "ref_min": Decimal("10"),
        "ref_max": Decimal("20"),
    }
    assert get_deviation(result) == "below"
