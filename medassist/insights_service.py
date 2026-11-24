from collections.abc import Mapping
from decimal import Decimal
from operator import ge, gt, le, lt
from typing import Any

from medassist.deficiency_rules import REFERENCE_RULES
from medassist.integration import DocumentRepository
from medassist.schemas import DeviationStatus, InsightResponse

_OPERATORS = {"lt": lt, "lte": le, "gt": gt, "gte": ge}


def get_deviation(result: Mapping[str, Any]) -> DeviationStatus:
    """Compare a confirmed result with its stored numeric reference bounds."""
    value = result.get("value")
    lower = result.get("ref_min")
    upper = result.get("ref_max")
    if result.get("is_confirmed_by_user") is not True or value is None:
        return "unknown"
    if lower is None and upper is None:
        return "unknown"
    if any(
        isinstance(number, Decimal) and not number.is_finite()
        for number in (value, lower, upper)
    ):
        return "unknown"
    if lower is not None and upper is not None and lower > upper:
        return "unknown"
    if lower is not None and value < lower:
        return "below"
    if upper is not None and value > upper:
        return "above"
    return "in_range"


def _matches_rule(result: Mapping[str, Any], rule: Mapping[str, Any]) -> bool:
    value, unit = result.get("value"), result.get("unit")
    if not unit or not unit.strip():
        return False

    rule_unit = rule.get("unit")
    if rule.get("threshold_source") == "ref_min":
        return (rule_unit is None or unit == rule_unit) and get_deviation(result) == "below"

    if value is None or unit != rule_unit:
        return False
    if isinstance(value, Decimal) and not value.is_finite():
        return False

    threshold = rule.get("threshold_value")
    if threshold is None:
        return False
    if isinstance(threshold, Decimal) and not threshold.is_finite():
        return False
    operator = rule.get("condition_operator")
    if operator == "between":
        upper = rule.get("threshold_max")
        if isinstance(upper, Decimal) and not upper.is_finite():
            return False
        return upper is not None and threshold <= value <= upper
    compare = _OPERATORS.get(operator)
    return compare is not None and compare(value, threshold)


def find_deficiency_rule(result: Mapping[str, Any], rules_by_code: Mapping[str, list[dict]]):
    if result.get("is_confirmed_by_user") is not True:
        return None
    code = result.get("indicator_code")
    for rule in rules_by_code.get(code, []):
        if code == "HGB" and rule.get("threshold_source") != "ref_min":
            continue
        if _matches_rule(result, rule):
            return rule
    default_rule = REFERENCE_RULES.get(code)
    if default_rule is not None and _matches_rule(result, default_rule):
        return default_rule
    return None


def load_deficiency_rules(repository: DocumentRepository, results: list[dict]) -> dict[str, list[dict]]:
    rules_by_code: dict[str, list[dict]] = {}
    codes = {row["indicator_code"] for row in results if row.get("is_confirmed_by_user") is True}
    if codes:
        for rule in repository.list_deficiency_rules(indicator_codes=codes):
            if rule.get("is_active", True):
                rules_by_code.setdefault(rule["indicator_code"], []).append(rule)
    return rules_by_code


def get_insights(repository: DocumentRepository, *, owner_id: str) -> list[InsightResponse]:
    results = [
        row for row in repository.list_confirmed_results(owner_id=owner_id)
        if row.get("is_confirmed_by_user") is True
    ]
    if not results:
        return []

    rules_by_code = load_deficiency_rules(repository, results)

    insights = []
    for row in results:
        rule = find_deficiency_rule(row, rules_by_code)
        insight = InsightResponse.model_validate({**row, "status": get_deviation(row), "rule": rule})
        insights.append(insight)
    return insights
