import argparse
import json
import os
from dataclasses import dataclass, replace
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

ISSUED_DATE = "2026-11-10"


@dataclass(frozen=True)
class Row:
    code: str
    raw: str
    value: str | None
    unit: str = "u"
    ref: str = "1.0 - 9.0"
    lower: str | None = "1.0"
    upper: str | None = "9.0"
    female: str | None = None
    warning: str | None = None
    label: str | None = None

    def expected(self):
        needs_review = self.value is None or not self.unit or (
            self.lower is None and self.upper is None
        )
        confidence = "low" if self.value is None else (
            "medium" if needs_review else "high"
        )
        return {
            "indicator_code": self.code, "raw_value": self.raw or None, "value": self.value,
            "unit": self.unit or None, "ref_min": self.lower, "ref_max": self.upper,
            "ref_text": f"М: {self.ref} | Ж: {self.female}" if self.female else self.ref or None,
            "ref_sex": None, "measured_at": ISSUED_DATE, "parse_confidence": confidence,
            "needs_review": needs_review, "is_confirmed_by_user": False, "source": "parser",
        }


BASIC = (
    Row("HCT", "42.5", "42.5", "%", "39.0-49.0", "39.0", "49.0", label="Гематокрит (HCT)"),
    Row("HGB", "132.5", "132.5", "г/л", "120.0-150.0", "120.0", "150.0", label="Гемоглобин (HGB)"),
    Row("RBC", "4.52", "4.52", "10^12/л", "3.8-5.1", "3.8", "5.1", label="Эритроциты (RBC)"),
    Row("PLT", "250", "250", "10^9/л", "180.0-320.0", "180.0", "320.0", label="Тромбоциты (PLT)"),
    Row("WBC", "6.2", "6.2", "10^9/л", "4.0-9.0", "4.0", "9.0", label="Лейкоциты (WBC)"),
)
EXTENDED = BASIC + (
    Row("MCV", "88.0", "88.0", "фл", "80.0-100.0", "80.0", "100.0",
        label="Средний объём эритроцитов (MCV)"),
    Row("RDW", "12.8", "12.8", "%", "11.5-14.5", "11.5", "14.5", label="RDW (RDW)"),
    Row("MCH", "29.5", "29.5", "пг", "27.0-34.0", "27.0", "34.0",
        label="Средний гемоглобин эритроцита (MCH)"),
    Row("MCHC", "335", "335", "г/л", "320.0-360.0", "320.0", "360.0", label="MCHC (MCHC)"),
)
HCT, HGB, RBC, PLT, WBC = BASIC
UNKNOWN = Row("Ксено-индекс (XENO)", "7.7", "7.7", "ед.", "1.0-10.0",
              "1.0", "10.0", warning="unknown_indicator")
FORMULA = (
    Row("NEUT", "55", "55", "%", "47.0-72.0", "47.0", "72.0", label="Нейтрофилы % (NEUT)"),
    Row("LYMPH", "35", "35", "%", "19.0-37.0", "19.0", "37.0", label="Лимфоциты % (LYMPH)"),
    Row("MONO", "7", "7", "%", "3.0-11.0", "3.0", "11.0", label="Моноциты % (MONO)"),
    Row("EO", "2", "2", "%", "0.5-5.0", "0.5", "5.0", label="Эозинофилы % (EO)"),
    Row("BASO", "1", "1", "%", "0.0-1.0", "0.0", "1.0", label="Базофилы % (BASO)"),
)
FORMULA_ALIASES = {row.code.casefold(): row.code for row in FORMULA}
SEX_REFS = (
    replace(BASIC[0], female="35.0-45.0", lower=None, upper=None, warning="sex_reference_pending"),
    replace(BASIC[1], ref="130.0-170.0", female="120.0-150.0",
            lower=None, upper=None, warning="sex_reference_pending"),
    *BASIC[2:],
)


@dataclass(frozen=True)
class Case:
    name: str
    rows: tuple[Row, ...]
    template: str = "basic"
    low_coverage: bool = False
    pages: int = 1

    def expected(self):
        results = []
        warnings = []
        for row in self.rows:
            if row.warning:
                warnings.append({"code": row.warning, "indicator": row.code, "page": 1})
            if row.warning not in {"unknown_indicator", "duplicate_indicator"}:
                results.append(row.expected())
        if self.low_coverage and results:
            warnings.append({"code": "low_coverage", "indicator": None, "page": None})
        confidence = "high"
        if warnings or any(row["needs_review"] for row in results):
            confidence = "medium"
        if self.low_coverage:
            confidence = "low"
        return {
            "template": self.template, "status": "parsed" if results else "failed",
            "parse_error_code": None if results else "PARSE_NO_INDICATORS",
            "parse_confidence": confidence if results else None,
            "results": results, "warnings": warnings,
        }


def basic_case(name: str, **changes) -> Case:
    return Case(name, (replace(BASIC[0], **changes), *BASIC[1:]))


CASES = (
    Case("S01_basic", BASIC),
    Case("S02_extended", EXTENDED, "extended"),
    Case("S03_decimal_comma", (HCT, replace(HGB, raw="132,5"), RBC, PLT, WBC)),
    Case("S04_grouped_digits", (HCT, HGB, RBC, replace(PLT, raw="1 250", value="1250"), WBC)),
    Case("S05_unicode_minus", (*BASIC[:4],
                              replace(WBC, raw="−2.0", value=None, warning="negative_value"))),
    Case("S06_bounded_values", (*BASIC[:3],
                                replace(PLT, raw=">100", value=None, warning="bounded_value"),
                                replace(WBC, raw="<0.5", value=None, warning="bounded_value"))),
    Case("S07_qualitative", (HCT, replace(HGB, raw="не обнаружено", value=None), RBC, PLT,
                            replace(WBC, raw="negative", value=None))),
    basic_case("S08_missing_value", raw="", value=None, warning="missing_value"),
    Case("S09_unparseable", (HCT, HGB, replace(RBC, raw="abc", value=None,
                                             warning="unparseable_value"), PLT, WBC)),
    Case("S10_one_sided_references", (HCT, replace(HGB, ref="от 120", lower="120", upper=None),
                                     RBC, PLT, replace(WBC, ref="до 5.0", lower=None, upper="5.0"))),
    Case("S11_sex_references", SEX_REFS),
    Case("S12_duplicate", (*BASIC, replace(HGB, raw="140.0", value="140.0",
                                           warning="duplicate_indicator"))),
    Case("S13_unknown", (*BASIC, UNKNOWN)),
    Case("S14_partial_basic", (HGB, RBC, WBC), low_coverage=True),
    Case("S15_basic_threshold", BASIC[:4]),
    Case("S16_partial_extended", BASIC[:4], "extended", low_coverage=True),
    Case("S17_extended_threshold", BASIC, "extended"),
    Case("S18_no_indicators", ()),
    Case("S19_formula", (*BASIC, *FORMULA)),
    Case("five_pages", EXTENDED, "extended", pages=5),
    basic_case("missing_unit", unit=""),
    basic_case("missing_reference", ref="", lower=None, upper=None),
)


@lru_cache
def register_font() -> None:
    paths = [
        os.getenv("MEDASSIST_FIXTURE_FONT"),
        Path(os.getenv("WINDIR", "C:/Windows")) / "Fonts/arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
    ]
    for path in paths:
        if path and Path(path).is_file():
            pdfmetrics.registerFont(TTFont("Fixture", str(path)))
            return
    raise RuntimeError("Set MEDASSIST_FIXTURE_FONT to a Unicode TrueType font path")


def render(case: Case) -> bytes:
    register_font()
    buf = BytesIO()
    pdf = Canvas(buf, pagesize=(595, 842), invariant=1)
    pdf.setTitle(f"Synthetic MedAssist {case.name}")
    split_refs = any(row.female is not None for row in case.rows)
    for page in range(case.pages):
        pdf.setFont("Fixture", 11)
        pdf.drawString(45, 790, f"SYNTHETIC / {case.template} / {page + 1}")
        pdf.drawString(45, 772, f"Дата выдачи: {ISSUED_DATE}")
        if not case.rows:
            pdf.drawString(45, 750, "Справка об оплате медицинских услуг (синтетическая)")
            pdf.showPage()
            continue
        headings = ("Показатель", "Результат", "Единицы")
        headings += ("Референс М", "Референс Ж") if split_refs else ("Референс",)
        positions = (45, 285, 365, 423, 500)
        for x, title in zip(positions, headings, strict=False):
            pdf.drawString(x, 750, title)
        pdf.line(45, 744, 560, 744)
        start = page * len(case.rows) // case.pages
        stop = (page + 1) * len(case.rows) // case.pages
        for line, row in enumerate(case.rows[start:stop], 1):
            female_ref = (row.female if row.female is not None else row.ref) if split_refs else ""
            values = (row.label or row.code, row.raw, row.unit, row.ref, female_ref)
            y = 750 - line * 24
            for x, value in zip(positions, values, strict=True):
                pdf.drawString(x, y, value)
            pdf.line(45, y - 6, 560, y - 6)
        pdf.showPage()
    pdf.save()
    return buf.getvalue()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("fixtures/l2"))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    for case in CASES:
        (args.output / f"{case.name}.pdf").write_bytes(render(case))
        expected = json.dumps(case.expected(), ensure_ascii=False, indent=2)
        (args.output / f"{case.name}.json").write_text(expected + "\n", encoding="utf-8")
    print(f"{len(CASES)} synthetic PDF/JSON pairs in {args.output}")


if __name__ == "__main__":
    main()
