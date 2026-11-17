from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

Template = Literal["basic", "extended"]
Confidence = Literal["high", "medium", "low"]
DocumentStatus = Literal["pending", "processing", "parsed", "failed"]
WarningCode = Literal[
    "duplicate_indicator", "unknown_indicator", "unparseable_value",
    "missing_value", "negative_value", "bounded_value", "sex_reference_pending",
    "invalid_reference", "low_coverage",
]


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
