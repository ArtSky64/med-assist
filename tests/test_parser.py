import json
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from medassist.normalization import normalize_reference, normalize_value
from medassist.parser import ALIASES, EXTENDED, parse_pdf
from medassist.schemas import ParseResult
from scripts.generate_fixtures import BASIC, CASES, FORMULA_ALIASES, Case, Row, render

EXPECTED_PDF = Path(__file__).with_name("fixtures") / "pdf" / "expected"


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
def test_fixture_matches_independent_expected_json(case):
    expected = json.loads((EXPECTED_PDF / f"{case.name}.json").read_text(encoding="utf-8"))
    result = parse_pdf(render(case), case.template, aliases={**ALIASES, **FORMULA_ALIASES})
    assert expected == case.expected()
    assert result.model_dump(mode="json") == expected
    assert ParseResult.model_validate_json(result.model_dump_json()) == result
    assert all(row.value is None or isinstance(row.value, Decimal) for row in result.results)


def test_synthetic_invitro_compatibility():
    path = Path(__file__).resolve().parents[1] / "invitro_mock_test.pdf"
    result = parse_pdf(path)
    assert result.template == "extended"
    assert {row.indicator_code for row in result.results} == EXTENDED
    mch = next(row for row in result.results if row.indicator_code == "MCH")
    assert mch.value == Decimal("27.6")
    assert (mch.ref_min, mch.ref_max) == (Decimal("27.0"), Decimal("34.0"))
    assert result.warnings == []


def test_reference_and_value_normalization():
    assert normalize_reference("−5,5 – −1") == (Decimal("-5.5"), Decimal("-1"), True)
    assert normalize_reference("≥ 12") == (Decimal("12"), None, True)
    assert normalize_reference("9 - 1") == (None, None, False)
    assert normalize_value(" \u00a0 2\u202f300,00") == (Decimal("2300.00"), None)
    assert normalize_value("1 23") == (None, "unparseable_value")
    assert normalize_value("    ") == (None, "missing_value")


def test_formula_with_configured_aliases_does_not_count_toward_coverage():
    neut = Row("NEUT", "55", "55", "%", label="Нейтрофилы % (NEUT)")
    lymph = Row("LYMPH", "35", "35", "%", label="Лимфоциты % (LYMPH)")
    aliases = {**ALIASES, "neut": "NEUT", "lymph": "LYMPH"}
    case = Case("formula", (*BASIC[:3], neut, lymph), low_coverage=True)
    parsed = parse_pdf(render(case), case.template, aliases=aliases)
    assert parsed.model_dump(mode="json") == case.expected()
    full_case = replace(case, rows=(*BASIC, neut, lymph), low_coverage=False)
    parsed = parse_pdf(render(full_case), full_case.template, aliases=aliases)
    assert parsed.model_dump(mode="json") == full_case.expected()


def test_pdf_generation_is_reproducible():
    assert render(CASES[0]) == render(CASES[0])
