"""Минимальный парсер текстовых PDF с ОАК в табличном формате ИНВИТРО.

Установка: pip install pymupdf
CLI: python invitro_oak_parser.py results.pdf
Импорт: from invitro_oak_parser import parse_oak_pdf

Работает с PDF, в которых текст можно выделить мышкой. OCR не используется.
"""

import argparse
import json
import re
from pathlib import Path

import fitz  # PyMuPDF


# Код результата и название показателя на русском.
MARKERS = {
    "гематокрит": ("HCT", "Гематокрит"),
    "гемоглобин": ("HGB", "Гемоглобин"),
    "эритроциты": ("RBC", "Эритроциты"),
    "mcv": ("MCV", "Средний объём эритроцита"),
    "rdw": ("RDW", "Ширина распределения эритроцитов"),
    "mch": ("MCH", "Среднее содержание Hb в эритроците"),
    "mchc": ("MCHC", "Средняя концентрация Hb в эритроцитах"),
    "тромбоциты": ("PLT", "Тромбоциты"),
    "лейкоциты": ("WBC", "Лейкоциты"),
}

NUMBER = re.compile(r"[-+]?\d+(?:[.,]\d+)?")


def _number(text: str) -> float | None:
    match = NUMBER.search(text.replace("\u2212", "-"))
    return float(match.group().replace(",", ".")) if match else None


def _text(words: list[tuple]) -> str:
    """Возвращает текст фрагмента по порядку сверху вниз, слева направо."""
    ordered = sorted(words, key=lambda word: (round(word[1] / 3), word[0]))
    return " ".join(str(word[4]) for word in ordered).strip()


def _parse_page(page) -> list[dict]:
    words = page.get_text("words")

    def header(label: str):
        return next((w for w in words if w[4].casefold() == label), None)

    result_head = header("результат")
    units_head = header("единицы")
    ref_head = header("референсные")
    if not (result_head and units_head and ref_head):
        return []  # Это не распознанная таблица ИНВИТРО.

    # Координаты колонок получаем из заголовка, а не задаём жёстко.
    result_x, unit_x, ref_x = result_head[0], units_head[0], ref_head[0]
    comment_head = header("комментарии")
    comment_x = comment_head[0] if comment_head else page.rect.width
    table_y = result_head[3]

    markers = []
    for word in words:
        if word[1] <= table_y or word[0] >= result_x:
            continue
        key = str(word[4]).casefold().strip("():*.,")
        if key in MARKERS:
            code, name = MARKERS[key]
            markers.append((word[1], code, name))
    markers.sort(key=lambda x: x[0])

    results = []
    for i, (y, code, name) in enumerate(markers):
        next_y = markers[i + 1][0] if i + 1 < len(markers) else page.rect.height
        row = [w for w in words if y - 2 <= w[1] < next_y - 2]
        value_text = _text([w for w in row if result_x - 8 <= w[0] < unit_x - 8])
        unit_text = _text([w for w in row if unit_x - 8 <= w[0] < ref_x - 8])
        ref_text = _text([w for w in row if ref_x - 8 <= w[0] < comment_x - 8])

        value = _number(value_text)
        if value is None:
            continue  # Не подставляем выдуманные значения.

        ranges = NUMBER.findall(ref_text.replace("\u2212", "-"))
        reference = None
        if len(ranges) >= 2:
            reference = {
                "min": float(ranges[0].replace(",", ".")),
                "max": float(ranges[1].replace(",", ".")),
            }

        results.append({
            "code": code,
            "name": name,
            "value": value,
            "unit": unit_text,
            "reference": reference,
        })
    return results


def parse_oak_pdf(pdf: str | Path | bytes) -> dict:
    """Извлекает показатели ОАК из PDF ИНВИТРО; возвращает JSON-совместимый dict.

    Принимает путь либо содержимое PDF в bytes. Не сохраняет персональные данные.
    """
    if isinstance(pdf, bytes):
        doc = fitz.open(stream=pdf, filetype="pdf")
    else:
        doc = fitz.open(str(pdf))

    found = {}
    with doc:
        for page in doc:
            for item in _parse_page(page):
                found[item["code"]] = item

    if not found:
        raise ValueError(
            "Не удалось распознать ОАК: проверьте, что это текстовый PDF "
            "ИНВИТРО с колонками 'Результат', 'Единицы', 'Референсные'. "
            "Скан-копии без OCR не поддерживаются."
        )

    return {"source": "invitro", "test": "ОАК", "indicators": list(found.values())}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="PDF ИНВИТРО (ОАК) -> JSON")
    parser.add_argument("pdf", help="Путь к PDF-файлу")
    args = parser.parse_args()
    try:
        print(json.dumps(parse_oak_pdf(args.pdf), ensure_ascii=False, indent=2))
    except (ValueError, OSError, RuntimeError) as exc:
        parser.exit(1, f"Ошибка: {exc}\n")
