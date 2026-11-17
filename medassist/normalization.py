import re
from decimal import Decimal

_NUMBER = r"[+-]?(?:[0-9]{1,3}(?: [0-9]{3})+|[0-9]+)(?:[.,][0-9]+)?"
_VALUE = re.compile(rf"([<>≤≥])?\s*({_NUMBER})")
_RANGE = re.compile(rf"({_NUMBER})\s*[-–—]\s*({_NUMBER})")
_LIMIT = re.compile(rf"(до|от|[<>≤≥])\s*({_NUMBER})")


def _clean(raw: str) -> str:
    return " ".join(raw.replace("−", "-").casefold().split())


def _decimal(raw: str) -> Decimal:
    return Decimal(raw.replace(" ", "").replace(",", "."))


def normalize_value(raw: str) -> tuple[Decimal | None, str | None]:
    cleaned = _clean(raw)
    if not cleaned:
        return None, "missing_value"
    if cleaned in {"negative", "не обнаружено"}:
        return None, None
    match = _VALUE.fullmatch(cleaned)
    if not match:
        return None, "unparseable_value"
    if match[1]:
        return None, "bounded_value"
    value = _decimal(match[2])
    if value < 0:
        return None, "negative_value"
    return value, None


def normalize_reference(raw: str) -> tuple[Decimal | None, Decimal | None, bool]:
    cleaned = _clean(raw)
    if not cleaned or cleaned in {"-", "–", "—", "negative", "не обнаружено"}:
        return None, None, True
    match = _RANGE.fullmatch(cleaned)
    if match:
        lower, upper = _decimal(match[1]), _decimal(match[2])
        if lower <= upper:
            return lower, upper, True
    limit = _LIMIT.fullmatch(cleaned)
    if limit:
        number = _decimal(limit[2])
        if limit[1] in {"до", "<", "≤"}:
            return None, number, True
        return number, None, True
    return None, None, False
