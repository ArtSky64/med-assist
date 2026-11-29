from collections.abc import Mapping
from decimal import Decimal
from operator import ge, gt, le, lt
from typing import Any

from medassist.deficiency_rules import REFERENCE_RULES
from medassist.integration import DocumentRepository
from medassist.schemas import DeviationStatus, InsightResponse, ResultExplanationResponse

_OPERATORS = {"lt": lt, "lte": le, "gt": gt, "gte": ge}
_LAB_GUIDE = "https://www.medlineplus.gov/lab-tests/how-to-understand-your-lab-results/"
_EXPLANATIONS = {
    "HGB": ("Измеряет количество гемоглобина, белка, который переносит кислород.",
            "hemoglobin-test"),
    "FERRITIN": ("Измеряет ферритин в крови. Этот белок помогает организму хранить железо.",
                 "ferritin-blood-test"),
    "B12": ("Измеряет количество витамина B12.", "vitamin-b-test"),
    "VITAMIN_D": ("Измеряет уровень витамина D в крови.", "vitamin-d-test"),
}
_CODE_ALIASES = {
    "HEMOGLOBIN": "HGB",
    "FER": "FERRITIN",
    "VITAMIN_B12": "B12",
    "VIT_D": "VITAMIN_D",
    "VITD": "VITAMIN_D",
}


def _canonical_indicator_code(code: object) -> str:
    text = str(code or "").strip()
    upper = text.upper()
    if upper in _CODE_ALIASES:
        return _CODE_ALIASES[upper]
    return upper if upper in REFERENCE_RULES else text


def _canonical_code(result: Mapping[str, Any]) -> str:
    return _canonical_indicator_code(result.get("indicator_code"))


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
    code = _canonical_code(result)
    for rule in rules_by_code.get(code, []):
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
    return describe_results(repository, results)


def describe_results(repository: DocumentRepository, results: list[dict]) -> list[InsightResponse]:
    rules_by_code = load_deficiency_rules(repository, results)

    insights = []
    for row in results:
        rule = find_deficiency_rule(row, rules_by_code)
        insight = InsightResponse.model_validate({
            **row, "indicator_name": row.get("indicator_name") or row["indicator_code"],
            "status": get_deviation(row), "rule": rule,
        })
        insights.append(insight)
    return insights


def explain_result(result: InsightResponse) -> ResultExplanationResponse:
    context = "available"
    if not result.is_confirmed_by_user:
        context = "unconfirmed"
        message = "Сначала сверьте показатель с бланком и подтвердите результат."
    elif result.value is None:
        context = "insufficient"
        message = "Нет числового значения. Сохранённый текст передаёт ответ лаборатории."
    elif result.status == "unknown":
        context = "insufficient"
        message = "Для пояснения нужны числовые границы из бланка."
    else:
        message = {
            "below": "Значение ниже указанной нижней границы.",
            "above": "Значение выше указанной верхней границы.",
            "in_range": "Значение не выходит за указанные границы.",
        }[result.status]
        if _canonical_indicator_code(result.indicator_code) == "FERRITIN":
            if result.status == "below":
                message += " Низкий ферритин может отражать уменьшение запасов железа."
            elif result.status == "above":
                message += " Высокий ферритин может быть связан с запасами железа или воспалением."
        message += " Один результат сам по себе не объясняет причину и не определяет состояние здоровья."

    entry = _EXPLANATIONS.get(_canonical_indicator_code(result.indicator_code))
    sources = [_LAB_GUIDE]
    if entry:
        sources.append(f"https://medlineplus.gov/lab-tests/{entry[1]}/")
    return ResultExplanationResponse(
        result=result,
        what_it_measures=entry[0] if entry else None,
        interpretation=message,
        context_status=context,
        discuss_with="Врач, назначивший анализ, или врач первичного звена.",
        source_urls=sources,
    )
