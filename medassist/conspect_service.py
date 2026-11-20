import os
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from uuid import UUID, uuid4

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from medassist.schemas import DeviationStatus, DoctorQuestionResponse


def get_deviation(
    value: Decimal | None, ref_min: Decimal | None, ref_max: Decimal | None
) -> DeviationStatus:
    if value is None:
        return "unknown"
    if ref_min is not None and ref_max is not None:
        if value < ref_min:
            return "below"
        if value > ref_max:
            return "above"
        return "in_range"
    if ref_min is not None:
        if value < ref_min:
            return "below"
        return "in_range"
    if ref_max is not None:
        if value > ref_max:
            return "above"
        return "in_range"
    return "unknown"


def generate_questions(
    *,
    documents: list[dict],
    results: list[dict],
    medical_events: list[dict],
) -> list[DoctorQuestionResponse]:
    questions: list[DoctorQuestionResponse] = []
    seen_texts: set[str] = set()

    def add_question(
        text: str, reason: str, doc_id: UUID | None = None, event_id: UUID | None = None
    ):
        clean_text = text.strip()
        if len(clean_text) > 500:
            clean_text = clean_text[:497] + "..."
        if clean_text not in seen_texts:
            seen_texts.add(clean_text)
            questions.append(
                DoctorQuestionResponse(
                    id=uuid4(),
                    question_text=clean_text,
                    reason=reason,
                    generated_by="template",
                    document_id=doc_id,
                    medical_event_id=event_id,
                )
            )

    for res in results:
        if not res.get("is_confirmed_by_user"):
            continue
        val = res.get("value")
        if val is None:
            continue
        rmin = res.get("ref_min")
        rmax = res.get("ref_max")
        code = str(res.get("indicator_code", "")).upper()
        unit = res.get("unit") or ""
        dev = get_deviation(val, rmin, rmax)
        doc_id = res.get("document_id")

        if dev == "below":
            if code in {"HGB", "HEMOGLOBIN"}:
                add_question(
                    f"Уровень гемоглобина понижен ({val} {unit}). Стоит ли проверить обмен железа "
                    f"(ферритин, сывороточное железо)?",
                    "Показатель гемоглобина (HGB) ниже нормы",
                    doc_id=doc_id,
                )
            elif code in {"FERRITIN", "FER"}:
                add_question(
                    f"Уровень ферритина понижен ({val} {unit}). Указывает ли это на латентный "
                    f"дефицит железа?",
                    "Показатель ферритина ниже нормы",
                    doc_id=doc_id,
                )
            elif code in {"B12", "VITAMIN_B12"}:
                add_question(
                    f"Уровень витамина B12 ниже нормы ({val} {unit}). Требуется ли коррекция дефицита?",
                    "Показатель витамина B12 ниже нормы",
                    doc_id=doc_id,
                )
            elif code in {"VITAMIN_D", "VIT_D", "VITD"}:
                add_question(
                    f"Уровень витамина D ниже нормы ({val} {unit}). Рекомендуется ли приём витамина D3?",
                    "Показатель витамина D ниже нормы",
                    doc_id=doc_id,
                )
            else:
                add_question(
                    f"Показатель {code} ниже референсного интервала ({val} {unit} при норме "
                    f"{rmin or '—'}..{rmax or '—'}). Требуется ли дополнительное обследование?",
                    f"Показатель {code} ниже референса",
                    doc_id=doc_id,
                )
        elif dev == "above":
            if code in {"WBC", "LEUKOCYTES"}:
                add_question(
                    f"Уровень лейкоцитов повышен ({val} {unit}). Может ли это указывать на воспалительный "
                    f"или инфекционный процесс?",
                    "Показатель лейкоцитов (WBC) выше нормы",
                    doc_id=doc_id,
                )
            else:
                add_question(
                    f"Показатель {code} выше референсного интервала ({val} {unit} при норме "
                    f"{rmin or '—'}..{rmax or '—'}). Имеет ли это клиническое значение?",
                    f"Показатель {code} выше референса",
                    doc_id=doc_id,
                )

    for event in medical_events:
        if not event.get("is_significant"):
            continue
        ev_id = event.get("id")
        title = event.get("title") or "Событие"
        ev_type = event.get("event_type")
        if ev_type == "surgery":
            add_question(
                f"Стоит ли учитывать перенесённую операцию ({title}) при оценке результатов анализов?",
                "Отмечено значимое медицинское событие: операция",
                event_id=ev_id,
            )
        elif ev_type == "hospitalization":
            add_question(
                f"Могут ли недавняя госпитализация ({title}) и проведённая терапия отражаться "
                f"на текущих анализах?",
                "Отмечено значимое медицинское событие: госпитализация",
                event_id=ev_id,
            )
        elif ev_type == "chronic_condition":
            add_question(
                f"Требуется ли корректировка наблюдения по хроническому состоянию ({title})?",
                "Отмечено значимое медицинское событие: хроническое состояние",
                event_id=ev_id,
            )
        else:
            add_question(
                f"Стоит ли учитывать значимое событие '{title}' при обсуждении результатов?",
                "Отмечено значимое медицинское событие",
                event_id=ev_id,
            )

    for doc in documents:
        status = doc.get("validity_status")
        doc_id = doc.get("id")
        doc_title = doc.get("title") or doc.get("file_name") or "Анализ"
        expires_at = doc.get("expires_at")
        date_str = f" от {expires_at}" if expires_at else ""
        if status == "expired":
            add_question(
                f"Срок действия анализа '{doc_title}' истёк{date_str}. Необходимо ли повторно "
                f"сдать исследование перед консультацией?",
                f"Анализ '{doc_title}' истёк",
                doc_id=doc_id,
            )
        elif status == "expiring":
            add_question(
                f"Срок действия анализа '{doc_title}' скоро истекает{date_str}. Будет ли он "
                f"актуален к моменту приёма?",
                f"Срок действия анализа '{doc_title}' скоро истекает",
                doc_id=doc_id,
            )

    return questions


def _ensure_font() -> str:
    font_name = "MedAssistFont"
    if font_name in pdfmetrics.getRegisteredFontNames():
        return font_name

    candidates = [
        os.getenv("MEDASSIST_FIXTURE_FONT"),
        Path(os.getenv("WINDIR", "C:/Windows")) / "Fonts/arial.ttf",
        Path(os.getenv("WINDIR", "C:/Windows")) / "Fonts/calibri.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
    ]
    for p in candidates:
        if p and Path(p).is_file():
            try:
                pdfmetrics.registerFont(TTFont(font_name, str(p)))
                return font_name
            except Exception:
                continue

    return "Helvetica"


def render_conspect_pdf(
    *,
    documents: list[dict],
    results: list[dict],
    medical_events: list[dict],
    questions: list[DoctorQuestionResponse],
) -> bytes:
    font = _ensure_font()
    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        rightMargin=36,
        leftMargin=36,
        topMargin=36,
        bottomMargin=36,
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "DocTitle",
        parent=styles["Heading1"],
        fontName=font,
        fontSize=18,
        leading=22,
        textColor=colors.HexColor("#1A365D"),
        spaceAfter=10,
    )
    h2_style = ParagraphStyle(
        "DocHeading2",
        parent=styles["Heading2"],
        fontName=font,
        fontSize=13,
        leading=16,
        textColor=colors.HexColor("#2B6CB0"),
        spaceBefore=12,
        spaceAfter=6,
    )
    body_style = ParagraphStyle(
        "DocBody",
        parent=styles["Normal"],
        fontName=font,
        fontSize=9,
        leading=12,
        textColor=colors.HexColor("#2D3748"),
    )
    bold_style = ParagraphStyle(
        "DocBold",
        parent=body_style,
        fontSize=9,
        leading=12,
        textColor=colors.HexColor("#1A202C"),
    )
    disclaimer_style = ParagraphStyle(
        "DocDisclaimer",
        parent=styles["Normal"],
        fontName=font,
        fontSize=9,
        leading=13,
        textColor=colors.HexColor("#742A2A"),
    )

    story = []

    story.append(Paragraph("Медицинский конспект для приёма врача", title_style))
    story.append(Spacer(1, 4))

    disclaimer_text = (
        "<b>ВНИМАНИЕ:</b> Сервис носит исключительно справочно-информационный характер "
        "и <b>не ставит диагнозы</b>, не делает клинических назначений и не заменяет "
        "очную консультацию медицинского специалиста. Все данные подготовлены для "
        "совместного обсуждения с лечащим врачом."
    )
    disclaimer_table = Table([[Paragraph(disclaimer_text, disclaimer_style)]], colWidths=[520])
    disclaimer_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#FFF5F5")),
                ("BORDER", (0, 0), (-1, -1), 1, colors.HexColor("#FEB2B2")),
                ("PADDING", (0, 0), (-1, -1), 8),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ]
        )
    )
    story.append(disclaimer_table)
    story.append(Spacer(1, 10))

    story.append(Paragraph("1. Выбранные исследования", h2_style))
    doc_rows = [
        [
            Paragraph("Документ", bold_style),
            Paragraph("Тип", bold_style),
            Paragraph("Дата выдачи", bold_style),
            Paragraph("Действителен до", bold_style),
            Paragraph("Статус срока", bold_style),
        ]
    ]
    for d in documents:
        doc_rows.append(
            [
                Paragraph(str(d.get("title") or d.get("file_name") or d.get("id")), body_style),
                Paragraph(str(d.get("document_type") or "ОАК"), body_style),
                Paragraph(str(d.get("date_issued") or "—"), body_style),
                Paragraph(str(d.get("expires_at") or "—"), body_style),
                Paragraph(str(d.get("validity_status") or "unknown"), body_style),
            ]
        )
    doc_table = Table(doc_rows, colWidths=[160, 60, 90, 100, 110])
    doc_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EDF2F7")),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E0")),
                ("PADDING", (0, 0), (-1, -1), 4),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ]
        )
    )
    story.append(doc_table)
    story.append(Spacer(1, 10))

    story.append(Paragraph("2. Подтверждённые результаты анализов", h2_style))
    confirmed_results = [r for r in results if r.get("is_confirmed_by_user")]
    if confirmed_results:
        res_rows = [
            [
                Paragraph("Показатель", bold_style),
                Paragraph("Результат", bold_style),
                Paragraph("Единицы", bold_style),
                Paragraph("Референс", bold_style),
                Paragraph("Оценка", bold_style),
            ]
        ]
        for r in confirmed_results:
            val = r.get("value")
            val_str = str(val) if val is not None else str(r.get("raw_value") or "—")
            rmin = r.get("ref_min")
            rmax = r.get("ref_max")
            ref_str = r.get("ref_text")
            if not ref_str:
                if rmin is not None and rmax is not None:
                    ref_str = f"{rmin} – {rmax}"
                elif rmin is not None:
                    ref_str = f">= {rmin}"
                elif rmax is not None:
                    ref_str = f"<= {rmax}"
                else:
                    ref_str = "—"

            dev = get_deviation(val, rmin, rmax)
            dev_labels = {
                "below": "Ниже нормы (↓)",
                "above": "Выше нормы (↑)",
                "in_range": "В норме",
                "unknown": "—",
            }
            dev_label = dev_labels.get(dev, "—")
            dev_color = (
                "#E53E3E" if dev == "below" else ("#DD6B20" if dev == "above" else "#2D3748")
            )
            dev_style = ParagraphStyle("DevStyle", parent=body_style, textColor=colors.HexColor(dev_color))

            res_rows.append(
                [
                    Paragraph(str(r.get("indicator_code")), bold_style),
                    Paragraph(val_str, bold_style),
                    Paragraph(str(r.get("unit") or "—"), body_style),
                    Paragraph(str(ref_str), body_style),
                    Paragraph(dev_label, dev_style),
                ]
            )

        res_table = Table(res_rows, colWidths=[120, 90, 80, 120, 110])
        res_table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EDF2F7")),
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E0")),
                    ("PADDING", (0, 0), (-1, -1), 4),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ]
            )
        )
        story.append(res_table)
    else:
        story.append(
            Paragraph("Нет подтверждённых результатов по выбранным анализам.", body_style)
        )
    story.append(Spacer(1, 10))

    sig_events = [e for e in medical_events if e.get("is_significant")]
    if sig_events:
        story.append(Paragraph("3. Значимые медицинские события", h2_style))
        ev_rows = [
            [
                Paragraph("Дата", bold_style),
                Paragraph("Тип", bold_style),
                Paragraph("Событие", bold_style),
                Paragraph("Врач / Учреждение", bold_style),
            ]
        ]
        for e in sig_events:
            fac = ", ".join(filter(None, [e.get("doctor_name"), e.get("facility_name")])) or "—"
            ev_rows.append(
                [
                    Paragraph(str(e.get("event_date")), body_style),
                    Paragraph(str(e.get("event_type")), body_style),
                    Paragraph(str(e.get("title")), bold_style),
                    Paragraph(fac, body_style),
                ]
            )
        ev_table = Table(ev_rows, colWidths=[80, 100, 180, 160])
        ev_table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EDF2F7")),
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E0")),
                    ("PADDING", (0, 0), (-1, -1), 4),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ]
            )
        )
        story.append(ev_table)
        story.append(Spacer(1, 10))

    story.append(Paragraph("4. Рекомендуемые вопросы к врачу", h2_style))
    if questions:
        for idx, q in enumerate(questions, start=1):
            q_text = f"<b>{idx}. {q.question_text}</b>"
            story.append(Paragraph(q_text, body_style))
            if q.reason:
                r_text = f"<i>Основание: {q.reason}</i>"
                story.append(
                    Paragraph(
                        r_text,
                        ParagraphStyle(
                            "QReason",
                            parent=body_style,
                            fontSize=8,
                            leading=10,
                            textColor=colors.HexColor("#718096"),
                        ),
                    )
                )
            story.append(Spacer(1, 4))
    else:
        story.append(Paragraph("Вопросы отсутствуют.", body_style))

    doc.build(story)
    return buf.getvalue()
