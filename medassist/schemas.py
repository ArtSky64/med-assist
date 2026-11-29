from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

Template = Literal["basic", "extended"]
Confidence = Literal["high", "medium", "low"]
DocumentStatus = Literal["pending", "processing", "parsed", "failed"]
WarningCode = Literal[
    "duplicate_indicator", "unknown_indicator", "unparseable_value",
    "missing_value", "negative_value", "bounded_value", "sex_reference_pending",
    "invalid_reference", "low_coverage",
]
ValidityStatus = Literal["valid", "expiring", "expired", "unknown"]
DeviationStatus = Literal["below", "above", "in_range", "unknown"]


class ParseWarning(BaseModel):
    code: WarningCode
    indicator: str | None = None
    page: int | None = None


class LabResult(BaseModel):
    indicator_code: str
    raw_value: str | None
    value: Decimal | None
    unit: str | None
    ref_min: Decimal | None = None
    ref_max: Decimal | None = None
    ref_text: str | None = None
    ref_sex: Literal["male", "female"] | None = None
    measured_at: date | datetime | None = None
    parse_confidence: Confidence | None
    needs_review: bool
    is_confirmed_by_user: Literal[False] = False
    source: Literal["parser"] = "parser"


class ParseResult(BaseModel):
    status: Literal["parsed", "failed"]
    parse_error_code: Literal["PARSE_NO_INDICATORS"] | None = None
    template: Template
    parse_confidence: Confidence | None
    results: list[LabResult]
    warnings: list[ParseWarning]


class UploadResult(BaseModel):
    document_id: UUID
    parsing: ParseResult


class LabResultResponse(BaseModel):
    id: UUID
    document_id: UUID
    indicator_code: str
    raw_value: str | None = None
    value: Decimal | None = None
    unit: str | None = None
    ref_min: Decimal | None = None
    ref_max: Decimal | None = None
    ref_text: str | None = None
    ref_sex: str | None = None
    measured_at: date | datetime | None = None
    parse_confidence: Confidence | None = None
    needs_review: bool = True
    is_confirmed_by_user: bool = False
    source: Literal["parser", "manual"] = "parser"
    created_at: datetime | None = None
    updated_at: datetime | None = None


class LabResultUpdate(BaseModel):
    value: Decimal | None = None
    unit: str | None = None
    ref_min: Decimal | None = None
    ref_max: Decimal | None = None
    ref_sex: str | None = None


class InsightRuleResponse(BaseModel):
    id: UUID
    attention_level: Literal["info", "attention", "important"]
    explanation: str


class InsightResponse(LabResultResponse):
    indicator_name: str
    status: DeviationStatus
    rule: InsightRuleResponse | None = None


class IndicatorHistoryResponse(BaseModel):
    items: list[InsightResponse]
    total: int
    limit: int
    offset: int


class ResultExplanationResponse(BaseModel):
    result: InsightResponse
    what_it_measures: str | None
    interpretation: str
    context_status: Literal["available", "insufficient", "unconfirmed"]
    discuss_with: str
    source_urls: list[str]
    ai_status: Literal["not_used"] = "not_used"


class CatalogSearchItem(BaseModel):
    id: UUID
    kind: Literal["indicator", "rule"]
    indicator_code: str
    name: str
    unit: str | None
    explanation: str | None


class CatalogSearchResponse(BaseModel):
    items: list[CatalogSearchItem]
    total: int
    limit: int
    offset: int
    used_fallback: bool


class LabResultManualCreate(BaseModel):
    indicator_code: str = Field(..., min_length=1, max_length=64)
    raw_value: str | None = None
    value: Decimal | None = None
    unit: str | None = None
    ref_min: Decimal | None = None
    ref_max: Decimal | None = None
    ref_text: str | None = None
    ref_sex: str | None = None
    measured_at: date | None = None


class DocumentItem(BaseModel):
    id: UUID
    document_type: str = "oak"
    title: str | None = None
    file_name: str
    file_size_bytes: int
    mime_type: str = "application/pdf"
    parse_status: DocumentStatus
    parse_error_code: str | None = None
    parse_warnings: list[dict[str, Any]] = Field(default_factory=list)
    date_issued: date | None = None
    expires_at: date | None = None
    validity_status: ValidityStatus = "unknown"
    created_at: datetime
    updated_at: datetime | None = None


class DocumentListResponse(BaseModel):
    items: list[DocumentItem]
    total: int
    limit: int
    offset: int


class ConfirmResponse(BaseModel):
    document_id: UUID
    confirmed_count: int


class DoctorQuestionRule(BaseModel):
    doctor_question: str
    explanation: str


class DoctorQuestionContext(BaseModel):
    indicator_code: str
    value: Decimal
    unit: str
    ref_min: Decimal | None = None
    ref_max: Decimal | None = None
    rule: DoctorQuestionRule


class DoctorQuestionDraft(BaseModel):
    question_text: str
    reason: str
    generated_by: Literal["template", "qwen"] = "template"


class DoctorQuestionResponse(DoctorQuestionDraft):
    id: UUID
    document_id: UUID | None = None
    medical_event_id: UUID | None = None
    created_at: datetime | None = None


class MedicalEventRecord(BaseModel):
    id: UUID
    user_id: str
    event_type: Literal["surgery", "hospitalization", "vaccination", "chronic_condition", "other"]
    title: str
    description: str | None = None
    event_date: date
    facility_name: str | None = None
    doctor_name: str | None = None
    is_significant: bool = False
