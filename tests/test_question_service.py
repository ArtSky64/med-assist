from decimal import Decimal
from unittest.mock import Mock
from uuid import uuid4

import pytest

from medassist.question_service import generate_doctor_question
from medassist.schemas import DoctorQuestionContext, DoctorQuestionRule


@pytest.fixture
def context():
    return DoctorQuestionContext(
        indicator_code="HGB", value=Decimal("9"), unit="г/л",
        ref_min=Decimal("10"), ref_max=None,
        rule=DoctorQuestionRule(
            doctor_question="  Стоит ли обсудить результат?  ",
            explanation="Синтетический результат ниже сохранённой границы.",
        ),
    )


def test_question_service_returns_integrator_contract_without_ai(context):
    assert generate_doctor_question(context).model_dump() == {
        "question_text": "Стоит ли обсудить результат?",
        "reason": context.rule.explanation,
        "generated_by": "template",
    }


@pytest.mark.parametrize(("answer", "source", "text"), [
    ("Как понять результат?", "qwen", "Как понять результат?"),
    (None, "template", "Стоит ли обсудить результат?"),
    ("А" * 200 + "?", "template", "Стоит ли обсудить результат?"),
    ("Стоит ли начать лечение?", "template", "Стоит ли обсудить результат?"),
    ("Как понять\u2028результат?", "template", "Стоит ли обсудить результат?"),
])
def test_question_service_shares_context_and_keeps_rule_reason(context, answer, source, text):
    document_id = uuid4()
    refine = Mock(return_value=answer)
    question = generate_doctor_question(context, refine=refine, document_id=document_id)
    refine.assert_called_once_with(context, document_id)
    assert question.question_text == text
    assert question.generated_by == source
    assert question.reason == context.rule.explanation
