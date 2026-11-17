import re
from collections.abc import Mapping
from datetime import date, datetime
from pathlib import Path

import pymupdf

from medassist.normalization import normalize_reference, normalize_value
from medassist.schemas import LabResult, ParseResult, ParseWarning, Template

BASIC = frozenset({"HCT", "HGB", "RBC", "PLT", "WBC"})
EXTENDED = BASIC | {"MCV", "RDW", "MCH", "MCHC"}
ALIASES = {
    **{code.casefold(): code for code in EXTENDED},
    "гематокрит": "HCT",
    "гемоглобин": "HGB",
    "эритроциты": "RBC",
    "тромбоциты": "PLT",
    "лейкоциты": "WBC",
}
_PAREN_CODE = re.compile(r"\(([^()]+)\)\s*[*.,]*$")
_ISSUED_DATE = re.compile(r"^дата выдачи\s*:\s*(\d{4}-\d{2}-\d{2})$", re.IGNORECASE)

Word = tuple[float, float, float, float, str, int, int, int]
Pages = list[list[Word]]
MAX_BYTES = 10 * 1024 * 1024


class InvalidPDF(ValueError):
    def __init__(self, message: str, code: str = "PARSE_INVALID_PDF"):
        super().__init__(message)
        self.code = code


def extract_pages(data: bytes) -> Pages:
    """Validate upload content and return detached coordinates for parsing."""
    try:
        with pymupdf.open(stream=data, filetype="pdf") as pdf:
            if not pdf.is_pdf or pdf.is_repaired:
                raise InvalidPDF("Повреждённый PDF")
            # needs_pass misses encryption with an empty user password.
            if pdf.needs_pass or pdf.xref_get_key(-1, "Encrypt")[0] != "null":
                raise InvalidPDF("Зашифрованные PDF не поддерживаются", "PARSE_ENCRYPTED")
            if not 1 <= pdf.page_count <= 5:
                raise InvalidPDF(
                    "PDF должен содержать от одной до пяти страниц", "PARSE_TOO_MANY_PAGES",
                )
            pages = [page.get_text("words") for page in pdf]
    except (RuntimeError, ValueError) as exc:
        if isinstance(exc, InvalidPDF):
            raise
        raise InvalidPDF("Не удалось прочитать PDF") from exc
    if not any(pages):
        raise InvalidPDF("В PDF отсутствует текстовый слой", "PARSE_NO_TEXT_LAYER")
    return pages


def _rows(words: list[Word]):
    row = []
    baseline = None
    for word in sorted(words, key=lambda word: word[3]):
        if baseline is None or abs(word[3] - baseline) > 3:
            if row:
                yield sorted(row, key=lambda word: word[0])
            row, baseline = [], word[3]
        row.append(word)
    if row:
        yield sorted(row, key=lambda word: word[0])


def _columns(row: list[Word]) -> list[tuple[float, str]] | None:
    headers = {
        "результат": "value", "value": "value", "result": "value",
        "единицы": "unit", "unit": "unit", "units": "unit",
        "референсные": "ref", "референс": "ref", "reference": "ref",
        "м": "male", "m": "male", "male": "male",
        "ж": "female", "f": "female", "female": "female",
        "комментарии": "comment", "comments": "comment",
    }
    cols: list[tuple[float, str]] = []
    for word in row:
        name = headers.get(word[4].casefold())
        if name is None:
            continue
        if name in {"male", "female"} and cols and cols[-1][1] == "ref":
            x = cols[-1][0]
            if word[0] - x <= 75:
                cols[-1] = (x, name)
                continue
        cols.append((word[0], name))
    names = [name for _, name in cols]
    body = names[:-1] if names and names[-1] == "comment" else names
    refs = body[2:]
    if body[:2] == ["value", "unit"] and (
        refs == ["ref"] or (len(set(refs)) == len(refs) and set(refs) in (
            {"male", "female"}, {"ref", "male", "female"},
        ))
    ):
        return cols
    return None


def _table(words: list[Word]):
    columns = None
    previous_y = None
    pending: dict[str, str] = {}
    for row in _rows(words):
        header = _columns(row)
        if header:
            if pending:
                yield pending
                pending = {}
            columns = header
            previous_y = row[0][3]
            continue
        if columns is None:
            continue
        if row[0][3] - previous_y > 35:
            if pending:
                yield pending
                pending = {}
            columns = None
            continue
        previous_y = row[0][3]
        cells: dict[str, list[str]] = {}
        for word in row:
            column = "label"
            for x, name in columns:
                if word[0] < x - 8:
                    break
                column = name
            cells.setdefault(column, []).append(word[4])
        fields = {name: " ".join(parts) for name, parts in cells.items()}
        label = fields.get("label", "")
        previous_label = pending.get("label", "")
        if (
            pending and previous_label.count("(") > previous_label.count(")")
            and label.endswith(")") and not fields.keys() & {"value", "unit"}
        ):
            pending["label"] += " " + label
            for name in ("ref", "male", "female"):
                if name in fields and name not in pending:
                    pending[name] = fields[name]
            continue
        if pending:
            yield pending
        pending = fields if label else {}
    if pending:
        yield pending


def parse_pages(
    pages: Pages,
    template: Template | None = None,
    measured_at: date | datetime | None = None,
    aliases: Mapping[str, str] = ALIASES,
) -> ParseResult:
    if measured_at is None and pages:
        for row in _rows(pages[0]):
            match = _ISSUED_DATE.fullmatch(" ".join(word[4] for word in row))
            if match:
                try:
                    measured_at = date.fromisoformat(match[1])
                except ValueError:
                    pass
                break
    results: dict[str, LabResult] = {}
    warnings = []
    for page, words in enumerate(pages, 1):
        for cells in _table(words):
            label = cells["label"]
            key = label.casefold().strip("():*.,")
            code = aliases.get(key)
            suffix = _PAREN_CODE.search(label)
            if code is None and suffix:
                code = aliases.get(suffix[1].strip().casefold())
            if code is None and " (" in label:
                # INVITRO prints a canonical abbreviation before its description.
                prefix = key.split(maxsplit=1)[0].strip("():*.,") if key else ""
                prefix_code = aliases.get(prefix)
                if prefix_code and prefix_code.casefold() == prefix:
                    code = prefix_code
            if code is None:
                if cells.keys() & {"value", "unit", "ref", "male", "female"}:
                    warnings.append(ParseWarning(code="unknown_indicator", indicator=label, page=page))
                continue
            if code in results:
                warnings.append(ParseWarning(code="duplicate_indicator", indicator=code, page=page))
                continue

            raw = cells.get("value", "")
            value, warning = normalize_value(raw)
            ref_text = cells.get("ref")
            lower, upper, valid_ref = normalize_reference(ref_text or "")
            male, female = (cells.get(sex, "") for sex in ("male", "female"))
            if male and male == female and not ref_text:
                ref_text = male
                lower, upper, valid_ref = normalize_reference(ref_text)
                male = female = ""
            sex_refs = (male, female)
            if any(sex_refs):
                ref_text = f"М: {sex_refs[0]} | Ж: {sex_refs[1]}"
                valid_ref = all(normalize_reference(ref)[2] for ref in sex_refs)
                lower = upper = None
                warnings.append(ParseWarning(code="sex_reference_pending", indicator=code, page=page))

            if warning:
                warnings.append(ParseWarning(code=warning, indicator=code, page=page))
            if not valid_ref:
                warnings.append(ParseWarning(code="invalid_reference", indicator=code, page=page))
            needs_review = value is None or not cells.get("unit") or (
                lower is None and upper is None
            )
            confidence = "low" if value is None else "medium" if needs_review else "high"
            results[code] = LabResult(
                indicator_code=code, raw_value=raw or None, value=value, unit=cells.get("unit"),
                ref_min=lower, ref_max=upper, ref_text=ref_text, measured_at=measured_at,
                parse_confidence=confidence, needs_review=needs_review,
            )

    codes = results.keys()
    template = template or ("extended" if codes & (EXTENDED - BASIC) else "basic")
    required, minimum = (EXTENDED, 5) if template == "extended" else (BASIC, 4)
    low_coverage = len(codes & required) < minimum
    if low_coverage and results:
        warnings.append(ParseWarning(code="low_coverage"))
    confidence = None
    if results:
        confidence = "low" if low_coverage else "medium" if warnings or any(
            row.needs_review for row in results.values()
        ) else "high"
    return ParseResult(
        status="parsed" if results else "failed", template=template,
        parse_error_code=None if results else "PARSE_NO_INDICATORS",
        parse_confidence=confidence, results=list(results.values()), warnings=warnings,
    )


def parse_pdf(
    pdf: str | Path | bytes,
    template: Template | None = None,
    measured_at: date | datetime | None = None,
    aliases: Mapping[str, str] = ALIASES,
) -> ParseResult:
    data = pdf if isinstance(pdf, bytes) else Path(pdf).read_bytes()
    return parse_pages(extract_pages(data), template, measured_at, aliases)
