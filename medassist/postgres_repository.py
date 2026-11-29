from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import date, datetime, timezone
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import (
    UUID as SqlUUID,
)
from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    Integer,
    MetaData,
    Numeric,
    String,
    Table,
    Text,
    and_,
    delete,
    func,
    insert,
    select,
    true,
    update,
)
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from medassist.schemas import ParseResult, Template
from medassist.security import AuditEvent

logger = logging.getLogger(__name__)

metadata = MetaData()

users = Table(
    "users",
    metadata,
    Column("id", SqlUUID(as_uuid=True), primary_key=True),
    Column("email", String(255), nullable=False),
    Column("is_active", Boolean, nullable=False),
)

documents = Table(
    "documents",
    metadata,
    Column("id", SqlUUID(as_uuid=True), primary_key=True),
    Column("user_id", SqlUUID(as_uuid=True), nullable=False),
    Column("lab_template_id", SqlUUID(as_uuid=True)),
    Column("document_type", String(32), nullable=False),
    Column("title", String(255)),
    Column("file_name", String(255), nullable=False),
    Column("file_key", String(512), nullable=False),
    Column("file_size_bytes", BigInteger, nullable=False),
    Column("mime_type", String(128), nullable=False),
    Column("parse_status", String(32), nullable=False),
    Column("parse_error_code", String(64)),
    Column("parse_warnings", JSONB, nullable=False),
    Column("date_issued", Date),
    Column("expires_at", Date),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True)),
)

lab_templates = Table(
    "lab_templates",
    metadata,
    Column("id", SqlUUID(as_uuid=True), primary_key=True),
    Column("code", String(32), nullable=False),
    Column("is_active", Boolean, nullable=False),
)

indicator_dict = Table(
    "indicator_dict",
    metadata,
    Column("indicator_code", String(64), primary_key=True),
    Column("ru_name", String(255), nullable=False),
)

lab_results = Table(
    "lab_results",
    metadata,
    Column("id", SqlUUID(as_uuid=True), primary_key=True),
    Column("document_id", SqlUUID(as_uuid=True), nullable=False),
    Column("user_id", SqlUUID(as_uuid=True), nullable=False),
    Column("lab_template_id", SqlUUID(as_uuid=True), nullable=False),
    Column("indicator_code", String(64), nullable=False),
    Column("raw_value", Text),
    Column("value", Numeric(12, 4)),
    Column("unit", String(32)),
    Column("ref_min", Numeric(12, 4)),
    Column("ref_max", Numeric(12, 4)),
    Column("ref_text", String(255)),
    Column("ref_sex", String(8)),
    Column("ref_ranges", JSONB, nullable=False),
    Column("measured_at", Date),
    Column("parse_confidence", String(16)),
    Column("needs_review", Boolean, nullable=False),
    Column("is_confirmed_by_user", Boolean, nullable=False),
    Column("source", String(16), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True)),
)

medical_events = Table(
    "medical_events",
    metadata,
    Column("id", SqlUUID(as_uuid=True), primary_key=True),
    Column("user_id", SqlUUID(as_uuid=True), nullable=False),
    Column("event_type", String(32), nullable=False),
    Column("title", String(255), nullable=False),
    Column("description", Text),
    Column("event_date", Date, nullable=False),
    Column("facility_name", String(255)),
    Column("doctor_name", String(255)),
    Column("is_significant", Boolean, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True)),
)

doctor_questions = Table(
    "doctor_questions",
    metadata,
    Column("id", SqlUUID(as_uuid=True), primary_key=True),
    Column("user_id", SqlUUID(as_uuid=True), nullable=False),
    Column("document_id", SqlUUID(as_uuid=True)),
    Column("medical_event_id", SqlUUID(as_uuid=True)),
    Column("question_text", Text, nullable=False),
    Column("reason", Text, nullable=False),
    Column("generated_by", String(16), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

validity_rules = Table(
    "validity_rules",
    metadata,
    Column("id", SqlUUID(as_uuid=True), primary_key=True),
    Column("document_type", String(32), nullable=False),
    Column("validity_days", Integer),
    Column("expires_at_required", Boolean, nullable=False),
    Column("warning_days", Integer, nullable=False),
    Column("is_active", Boolean, nullable=False),
)

deficiency_rules = Table(
    "deficiency_rules",
    metadata,
    Column("id", SqlUUID(as_uuid=True), primary_key=True),
    Column("indicator_code", String(64), nullable=False),
    Column("condition_operator", String(16), nullable=False),
    Column("threshold_value", Numeric(12, 4)),
    Column("threshold_max", Numeric(12, 4)),
    Column("threshold_source", Text, nullable=False),
    Column("unit", String(32)),
    Column("possible_deficiency", String(255), nullable=False),
    Column("attention_level", String(16), nullable=False),
    Column("explanation", Text, nullable=False),
    Column("doctor_question", Text, nullable=False),
    Column("is_active", Boolean, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

audit_log = Table(
    "audit_log",
    metadata,
    Column("id", BigInteger, primary_key=True),
    Column("user_id", SqlUUID(as_uuid=True)),
    Column("action", String(64), nullable=False),
    Column("entity_type", String(64)),
    Column("entity_id", SqlUUID(as_uuid=True)),
    Column("ip_address", INET),
    Column("user_agent", Text),
    Column("created_at", DateTime(timezone=True), nullable=False),
)


def _anonymize_audit_rows(session, owner: UUID) -> None:
    session.execute(
        update(audit_log)
        .where(audit_log.c.user_id == owner)
        .values(user_id=None, ip_address=None, user_agent=None, entity_id=None)
    )


def _owner_uuid(owner_id: str) -> UUID | None:
    try:
        return UUID(str(owner_id))
    except (TypeError, ValueError):
        return None


def _as_uuid(value: object) -> UUID | None:
    if value is None or isinstance(value, UUID):
        return value
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        return None


def _as_date(value: date | datetime | None) -> date | None:
    return value.date() if isinstance(value, datetime) else value


def _sex_to_db(value: object) -> str | None:
    if value in ("male", "M"):
        return "M"
    if value in ("female", "F"):
        return "F"
    return None


def _sex_from_db(value: str | None) -> str | None:
    if value == "M":
        return "male"
    if value == "F":
        return "female"
    return value


def _format_document(row: Mapping) -> dict:
    doc = dict(row)
    doc["id"] = _as_uuid(doc.get("id"))
    doc["parse_status"] = doc.get("parse_status") or "pending"
    doc["parse_warnings"] = doc.get("parse_warnings") or []
    doc["document_type"] = doc.get("document_type") or "oak"
    doc["file_name"] = doc.get("file_name") or "document.pdf"
    doc["file_size_bytes"] = doc.get("file_size_bytes") or 0
    doc["mime_type"] = doc.get("mime_type") or "application/pdf"
    doc["title"] = doc.get("title") or doc["file_name"]
    doc.setdefault("parse_error_code", None)
    doc.setdefault("date_issued", None)
    doc.setdefault("expires_at", None)
    doc.setdefault("updated_at", None)
    return doc


def _format_result(row: Mapping) -> dict:
    result = dict(row)
    result["id"] = _as_uuid(result.get("id"))
    result["document_id"] = _as_uuid(result.get("document_id"))
    result["ref_sex"] = _sex_from_db(result.get("ref_sex"))
    result.setdefault("raw_value", None)
    result.setdefault("value", None)
    result.setdefault("unit", None)
    result.setdefault("ref_min", None)
    result.setdefault("ref_max", None)
    result.setdefault("ref_text", None)
    result.setdefault("ref_sex", None)
    result.setdefault("measured_at", None)
    result.setdefault("parse_confidence", None)
    result.setdefault("updated_at", None)
    return result


class PostgresDocumentRepository:
    """PostgreSQL implementation of the shared DocumentRepository protocol.

    Every public method owns its session; writes commit exactly once and use
    owner-scoped predicates so a deleted owner or document cannot be written.
    """

    def __init__(self, session_factory: sessionmaker):
        self._sessions = session_factory

    @staticmethod
    def _template_id(session, template: Template | None) -> UUID:
        code = template or "basic"
        template_id = session.scalar(
            select(lab_templates.c.id).where(
                lab_templates.c.code == code,
                lab_templates.c.is_active.is_(True),
            )
        )
        if template_id is None:
            raise RuntimeError(f"Missing active lab template {code!r}; apply the database seed")
        return template_id

    def create_processing(
        self, *, document_id: UUID, owner_id: str, object_key: str,
        file_name: str, file_size_bytes: int,
        template: Template | None, measured_at: date | datetime | None,
    ) -> bool:
        owner = _owner_uuid(owner_id)
        if owner is None:
            return False
        with self._sessions() as session, session.begin():
            active_owner = session.scalar(
                select(users.c.id)
                .where(users.c.id == owner, users.c.is_active.is_(True))
                .with_for_update()
            )
            if active_owner is None:
                return False
            template_id = self._template_id(session, template)
            now = datetime.now(timezone.utc)
            session.execute(
                insert(documents).values(
                    id=document_id,
                    user_id=owner,
                    lab_template_id=template_id,
                    document_type="oak",
                    title=file_name,
                    file_name=file_name,
                    file_key=object_key,
                    file_size_bytes=file_size_bytes,
                    mime_type="application/pdf",
                    parse_status="processing",
                    parse_warnings=[],
                    date_issued=_as_date(measured_at),
                    created_at=now,
                    updated_at=now,
                )
            )
        return True

    def finish(
        self, *, document_id: UUID, owner_id: str, result: ParseResult | None,
        error_code: str | None = None,
        stale_before: datetime | None = None,
    ) -> bool | Literal["deleted"]:
        owner = _owner_uuid(owner_id)
        if owner is None:
            return "deleted"
        with self._sessions() as session, session.begin():
            doc = session.execute(
                select(documents).where(
                    documents.c.id == document_id,
                    documents.c.user_id == owner,
                )
            ).mappings().one_or_none()
            if doc is None:
                return "deleted"
            if doc["parse_status"] != "processing":
                return False

            update_doc = (
                update(documents)
                .where(
                    documents.c.id == document_id,
                    documents.c.user_id == owner,
                    documents.c.parse_status == "processing",
                )
            )
            if stale_before is not None:
                update_doc = update_doc.where(documents.c.created_at < stale_before)

            now = datetime.now(timezone.utc)
            if result is None:
                update_doc = update_doc.values(
                    parse_status="failed",
                    parse_error_code=error_code,
                    updated_at=now,
                )
            else:
                warnings = [
                    warning.model_dump() if hasattr(warning, "model_dump") else dict(warning)
                    for warning in result.warnings
                ]
                update_doc = update_doc.values(
                    parse_status=result.status,
                    parse_error_code=result.parse_error_code,
                    parse_warnings=warnings,
                    updated_at=now,
                )

            changed = session.execute(update_doc).rowcount
            if changed != 1:
                still_exists = session.scalar(
                    select(documents.c.id).where(
                        documents.c.id == document_id,
                        documents.c.user_id == owner,
                    )
                )
                return "deleted" if still_exists is None else False

            if result is not None:
                template_id = doc["lab_template_id"] or self._template_id(session, None)
                rows_by_code = {}
                for item in result.results:
                    row = item.model_dump() if hasattr(item, "model_dump") else dict(item)
                    rows_by_code.setdefault(row["indicator_code"], row)
                for code, row in rows_by_code.items():
                    session.execute(
                        insert(lab_results).values(
                            id=uuid4(),
                            document_id=document_id,
                            user_id=owner,
                            lab_template_id=template_id,
                            indicator_code=code,
                            raw_value=row.get("raw_value"),
                            value=row.get("value"),
                            unit=row.get("unit"),
                            ref_min=row.get("ref_min"),
                            ref_max=row.get("ref_max"),
                            ref_text=row.get("ref_text"),
                            ref_sex=_sex_to_db(row.get("ref_sex")),
                            ref_ranges={},
                            measured_at=_as_date(row.get("measured_at")) or doc["date_issued"],
                            parse_confidence=row.get("parse_confidence"),
                            needs_review=bool(row.get("needs_review", True)),
                            is_confirmed_by_user=False,
                            source="parser",
                            created_at=now,
                            updated_at=now,
                        )
                    )
        return True

    def list_documents(
        self, *, owner_id: str, limit: int = 50, offset: int = 0,
    ) -> tuple[list[dict], int]:
        owner = _owner_uuid(owner_id)
        if owner is None:
            return [], 0
        with self._sessions() as session:
            total = session.scalar(
                select(func.count()).select_from(documents).where(documents.c.user_id == owner)
            ) or 0
            rows = session.execute(
                select(documents)
                .where(documents.c.user_id == owner)
                .order_by(documents.c.created_at.desc(), documents.c.id.desc())
                .limit(limit)
                .offset(offset)
            ).mappings().all()
        return [_format_document(row) for row in rows], total

    def get_document(self, *, document_id: UUID, owner_id: str) -> dict | None:
        owner = _owner_uuid(owner_id)
        if owner is None:
            return None
        with self._sessions() as session:
            row = session.execute(
                select(documents).where(
                    documents.c.id == document_id,
                    documents.c.user_id == owner,
                )
            ).mappings().one_or_none()
        return _format_document(row) if row is not None else None

    def get_document_results(self, *, document_id: UUID, owner_id: str) -> list[dict] | None:
        owner = _owner_uuid(owner_id)
        if owner is None:
            return None
        with self._sessions() as session:
            doc_id = session.scalar(
                select(documents.c.id).where(
                    documents.c.id == document_id,
                    documents.c.user_id == owner,
                )
            )
            if doc_id is None:
                return None
            rows = session.execute(
                select(lab_results, indicator_dict.c.ru_name.label("indicator_name"))
                .outerjoin(indicator_dict, lab_results.c.indicator_code == indicator_dict.c.indicator_code)
                .where(
                    lab_results.c.document_id == document_id,
                    lab_results.c.user_id == owner,
                )
                .order_by(lab_results.c.created_at, lab_results.c.id)
            ).mappings().all()
        return [_format_result(row) for row in rows]

    def _confirmed_results_query(self, owner: UUID):
        return (
            select(lab_results, indicator_dict.c.ru_name.label("indicator_name"))
            .join(
                documents,
                and_(
                    lab_results.c.document_id == documents.c.id,
                    lab_results.c.user_id == documents.c.user_id,
                ),
            )
            .outerjoin(indicator_dict, lab_results.c.indicator_code == indicator_dict.c.indicator_code)
            .where(lab_results.c.user_id == owner, lab_results.c.is_confirmed_by_user.is_(True))
        )

    def list_confirmed_results(self, *, owner_id: str) -> list[dict]:
        owner = _owner_uuid(owner_id)
        if owner is None:
            return []
        with self._sessions() as session:
            rows = session.execute(
                self._confirmed_results_query(owner)
                .order_by(lab_results.c.measured_at, lab_results.c.created_at, lab_results.c.id)
            ).mappings().all()
        return [_format_result(row) for row in rows]

    def list_indicator_history(
        self, *, owner_id: str, indicator_code: str, unit: str, limit: int, offset: int,
    ) -> tuple[list[dict], int]:
        owner = _owner_uuid(owner_id)
        if owner is None:
            return [], 0
        matching = self._confirmed_results_query(owner).where(
            lab_results.c.indicator_code == indicator_code,
            func.btrim(lab_results.c.unit) == unit,
            lab_results.c.measured_at.is_not(None),
            lab_results.c.value.is_not(None),
        ).cte("matching")
        page = (
            select(matching).order_by(matching.c.measured_at, matching.c.id)
            .limit(limit).offset(offset).subquery()
        )
        totals = select(func.count().label("total")).select_from(matching).subquery()
        with self._sessions() as session:
            rows = session.execute(
                select(totals.c.total, page).select_from(totals.outerjoin(page, true()))
                .order_by(page.c.measured_at, page.c.id)
            ).mappings().all()
        return [_format_result(row) for row in rows if row["id"] is not None], rows[0]["total"]

    def list_deficiency_rules(self, *, indicator_codes: set[str]) -> list[dict]:
        if not indicator_codes:
            return []
        with self._sessions() as session:
            rows = session.execute(
                select(deficiency_rules)
                .where(
                    deficiency_rules.c.indicator_code.in_(sorted(indicator_codes)),
                    deficiency_rules.c.is_active.is_(True),
                )
                .order_by(deficiency_rules.c.indicator_code, deficiency_rules.c.created_at)
            ).mappings().all()
        return [dict(row) for row in rows]

    def get_validity_rule(self, document_type: str) -> dict | None:
        with self._sessions() as session:
            row = session.execute(
                select(validity_rules).where(
                    validity_rules.c.document_type == document_type,
                    validity_rules.c.is_active.is_(True),
                )
            ).mappings().one_or_none()
        return dict(row) if row is not None else None

    def update_lab_result(
        self, *, result_id: UUID, owner_id: str, updates: dict,
    ) -> dict | None:
        owner = _owner_uuid(owner_id)
        if owner is None:
            return None
        allowed = {"value", "unit", "ref_min", "ref_max", "ref_sex", "ref_text"}
        values = {key: value for key, value in updates.items() if key in allowed}
        if "ref_sex" in values:
            values["ref_sex"] = _sex_to_db(values["ref_sex"])
        values["updated_at"] = datetime.now(timezone.utc)
        with self._sessions() as session, session.begin():
            row = session.execute(
                update(lab_results)
                .where(
                    lab_results.c.id == result_id,
                    lab_results.c.user_id == owner,
                )
                .values(**values)
                .returning(*lab_results.c)
            ).mappings().one_or_none()
        return _format_result(row) if row is not None else None

    def confirm_document_results(self, *, document_id: UUID, owner_id: str) -> int | None:
        owner = _owner_uuid(owner_id)
        if owner is None:
            return None
        with self._sessions() as session, session.begin():
            doc_id = session.scalar(
                select(documents.c.id).where(
                    documents.c.id == document_id,
                    documents.c.user_id == owner,
                )
            )
            if doc_id is None:
                return None
            count = session.execute(
                update(lab_results)
                .where(
                    lab_results.c.document_id == document_id,
                    lab_results.c.user_id == owner,
                )
                .values(
                    is_confirmed_by_user=True,
                    needs_review=False,
                    updated_at=datetime.now(timezone.utc),
                )
            ).rowcount
        return count or 0

    def add_manual_result(
        self, *, document_id: UUID, owner_id: str, result_data: dict,
    ) -> dict | None | Literal["duplicate"]:
        owner = _owner_uuid(owner_id)
        if owner is None:
            return None
        session = self._sessions()
        try:
            with session.begin():
                doc = session.execute(
                    select(documents).where(
                        documents.c.id == document_id,
                        documents.c.user_id == owner,
                    )
                ).mappings().one_or_none()
                if doc is None:
                    return None
                code = result_data["indicator_code"]
                duplicate = session.scalar(
                    select(lab_results.c.id).where(
                        lab_results.c.document_id == document_id,
                        lab_results.c.user_id == owner,
                        lab_results.c.indicator_code == code,
                    )
                )
                if duplicate is not None:
                    return "duplicate"
                template_id = doc["lab_template_id"] or self._template_id(session, None)
                now = datetime.now(timezone.utc)
                result_id = uuid4()
                session.execute(
                    insert(lab_results).values(
                        id=result_id,
                        document_id=document_id,
                        user_id=owner,
                        lab_template_id=template_id,
                        indicator_code=code,
                        raw_value=result_data.get("raw_value"),
                        value=result_data.get("value"),
                        unit=result_data.get("unit"),
                        ref_min=result_data.get("ref_min"),
                        ref_max=result_data.get("ref_max"),
                        ref_text=result_data.get("ref_text"),
                        ref_sex=_sex_to_db(result_data.get("ref_sex")),
                        ref_ranges={},
                        measured_at=_as_date(result_data.get("measured_at")) or doc["date_issued"],
                        parse_confidence=None,
                        needs_review=True,
                        is_confirmed_by_user=False,
                        source="manual",
                        created_at=now,
                        updated_at=now,
                    )
                )
                row = session.execute(
                    select(lab_results).where(lab_results.c.id == result_id)
                ).mappings().one()
                return _format_result(row)
        except IntegrityError:
            return "duplicate"
        finally:
            session.close()

    def delete_document(self, *, document_id: UUID, owner_id: str) -> str | None:
        owner = _owner_uuid(owner_id)
        if owner is None:
            return None
        with self._sessions() as session, session.begin():
            file_key = session.scalar(
                select(documents.c.file_key).where(
                    documents.c.id == document_id,
                    documents.c.user_id == owner,
                )
            )
            if file_key is None:
                return None
            session.execute(
                delete(documents).where(
                    documents.c.id == document_id,
                    documents.c.user_id == owner,
                )
            )
        return file_key

    def delete_account(self, *, owner_id: str) -> list[str] | None:
        owner = _owner_uuid(owner_id)
        if owner is None:
            return None
        with self._sessions() as session, session.begin():
            locked_owner = session.scalar(
                select(users.c.id).where(users.c.id == owner).with_for_update()
            )
            if locked_owner is None:
                return None
            keys = list(
                session.scalars(
                    select(documents.c.file_key).where(documents.c.user_id == owner)
                ).all()
            )
            _anonymize_audit_rows(session, owner)
            session.execute(delete(users).where(users.c.id == owner))
        return keys

    def get_medical_events(
        self, *, owner_id: str, significant_only: bool = False,
    ) -> list[dict]:
        owner = _owner_uuid(owner_id)
        if owner is None:
            return []
        stmt = select(medical_events).where(medical_events.c.user_id == owner)
        if significant_only:
            stmt = stmt.where(medical_events.c.is_significant.is_(True))
        with self._sessions() as session:
            rows = session.execute(stmt.order_by(medical_events.c.event_date)).mappings().all()
        events = []
        for row in rows:
            event = dict(row)
            event["id"] = _as_uuid(event.get("id"))
            event["user_id"] = str(event["user_id"])
            events.append(event)
        return events

    def get_questions_for_documents(
        self, *, owner_id: str, document_ids: list[UUID],
    ) -> list[dict]:
        owner = _owner_uuid(owner_id)
        if owner is None or not document_ids:
            return []
        with self._sessions() as session:
            rows = session.execute(
                select(doctor_questions).where(
                    doctor_questions.c.user_id == owner,
                    doctor_questions.c.document_id.in_(document_ids),
                )
            ).mappings().all()
        return [dict(row) for row in rows]

    def save_doctor_questions(self, *, owner_id: str, questions: list[dict]) -> None:
        owner = _owner_uuid(owner_id)
        if owner is None or not questions:
            return
        now = datetime.now(timezone.utc)
        with self._sessions() as session, session.begin():
            for question in questions:
                document_id = _as_uuid(question.get("document_id"))
                if document_id is not None:
                    exists = session.scalar(
                        select(documents.c.id).where(
                            documents.c.id == document_id,
                            documents.c.user_id == owner,
                        )
                    )
                    if exists is None:
                        logger.warning("Skipping question for an unavailable document")
                        continue
                event_id = _as_uuid(question.get("medical_event_id"))
                if event_id is not None:
                    exists = session.scalar(
                        select(medical_events.c.id).where(
                            medical_events.c.id == event_id,
                            medical_events.c.user_id == owner,
                        )
                    )
                    if exists is None:
                        logger.warning("Skipping question for an unavailable medical event")
                        continue
                session.execute(
                    insert(doctor_questions).values(
                        id=_as_uuid(question.get("id")) or uuid4(),
                        user_id=owner,
                        document_id=document_id,
                        medical_event_id=event_id,
                        question_text=question["question_text"],
                        reason=question["reason"],
                        generated_by=question.get("generated_by", "template"),
                        created_at=question.get("created_at") or now,
                    )
                )

    def anonymize_audit_log(self, *, owner_id: str) -> None:
        owner = _owner_uuid(owner_id)
        if owner is None:
            return
        with self._sessions() as session, session.begin():
            _anonymize_audit_rows(session, owner)

    def record_audit_event(self, event: AuditEvent) -> None:
        actor = _owner_uuid(event.actor_id) if event.actor_id else None
        session = self._sessions()
        try:
            with session.begin():
                session.execute(
                    insert(audit_log).values(
                        user_id=actor,
                        action=event.action,
                        entity_type="document" if event.document_id else None,
                        entity_id=event.document_id,
                        created_at=event.occurred_at,
                    )
                )
        except IntegrityError:
            session.rollback()
            try:
                with session.begin():
                    session.execute(
                        insert(audit_log).values(
                            user_id=None,
                            action=event.action,
                            entity_type="document" if event.document_id else None,
                            entity_id=event.document_id,
                            created_at=event.occurred_at,
                        )
                    )
            except SQLAlchemyError:
                logger.warning("Could not write audit event")
        except SQLAlchemyError:
            logger.warning("Could not write audit event")
        finally:
            session.close()
