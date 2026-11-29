import re
import unicodedata
from collections.abc import Callable
from uuid import UUID

from medassist.schemas import DoctorQuestionContext, DoctorQuestionDraft

QuestionRefiner = Callable[[DoctorQuestionContext, UUID | None], str | None]


_FORBIDDEN = re.compile(
    r"\b(?:диагноз\w*|диагностир\w*|заболеван\w*|болезн\w*|синдром\w*|анеми\w*|"
    r"диабет\w*|инфекц\w*|лейкоз\w*|онколог\w*|рак|"
    r"лечен\w*|лечит\w*|вылеч\w*|назнач\w*|доз\w*|препарат\w*|лекарств\w*|"
    r"таблет\w*|капсул\w*|антибиот\w*|приним\w*|пропит\w*|пить|колоть|при[её]м|"
    r"diagnos\w*|treat\w*|prescri\w*|dosage\w*|medicat\w*)\b",
    re.IGNORECASE,
)


def filter_question(content: object) -> str | None:
    if not isinstance(content, str) or len(content) > 200:
        return None
    if any(unicodedata.category(char).startswith("C") or char in "\u2028\u2029" for char in content):
        return None
    question = unicodedata.normalize("NFKC", content).strip()
    if (
        not question.endswith("?") or question.count("?") != 1
        or len(question) > 200 or not any(char.isalpha() for char in question)
        or any(char in question for char in "<>&!#`*_[]{}")
        or re.search(r"(?<!\d)\.|\.(?!\d)", question)
        or _FORBIDDEN.search(question)
    ):
        return None
    return question


def generate_doctor_question(
    context: DoctorQuestionContext,
    *,
    refine: QuestionRefiner | None = None,
    document_id: UUID | None = None,
) -> DoctorQuestionDraft:
    """Build a question from a confirmed result and a rule that already matched."""
    refined = refine(context, document_id) if refine else None
    question = filter_question(refined)
    if question is not None:
        return DoctorQuestionDraft(
            question_text=question, reason=context.rule.explanation, generated_by="qwen",
        )

    template = context.rule.doctor_question.strip()
    if len(template) > 500:
        template = template[:497] + "..."
    return DoctorQuestionDraft(question_text=template, reason=context.rule.explanation)
