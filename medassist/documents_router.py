import logging
from collections.abc import Callable, Mapping
from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from sqlalchemy.exc import SQLAlchemyError

from medassist.conspect_service import generate_questions, render_conspect_pdf
from medassist.insights_service import (
    describe_results,
    explain_result,
    get_insights,
    load_deficiency_rules,
)
from medassist.integration import DocumentRepository, FileStorage, expire_stale_processing
from medassist.qwen import QwenQuestionRefiner
from medassist.schemas import (
    ConfirmResponse,
    DoctorQuestionResponse,
    DocumentItem,
    DocumentListResponse,
    IndicatorHistoryResponse,
    InsightResponse,
    LabResultManualCreate,
    LabResultResponse,
    LabResultUpdate,
    ResultExplanationResponse,
    ValidityStatus,
)
from medassist.security import AuditLog
from medassist.validity import DEFAULT_WARNING_DAYS, calculate_validity

logger = logging.getLogger(__name__)
_QWEN_STATUS_HEADERS = {
    "X-Qwen-Status": {
        "schema": {
            "type": "string",
            "enum": ["consent_required", "disabled", "unavailable", "rejected", "used", "not_applicable"],
        },
    },
}


def create_documents_router(
    *,
    get_owner: Callable[..., str],
    get_repository: Callable[..., DocumentRepository | None],
    get_storage: Callable[..., FileStorage | None],
    get_audit: Callable[..., AuditLog | None],
    qwen: QwenQuestionRefiner | None = None,
    get_validity_rule: Callable[[str], Mapping | None] | None = None,
) -> APIRouter:
    router = APIRouter(tags=["documents", "results", "conspect"])

    def require_repository(
        repo: DocumentRepository | None = Depends(get_repository),
    ) -> DocumentRepository:
        if repo is None:
            raise HTTPException(503, "Хранилище данных недоступно")
        return repo

    @router.get("/insights/me", response_model=list[InsightResponse])
    def list_my_insights(
        owner_id: Annotated[str, Depends(get_owner)],
        repo: Annotated[DocumentRepository, Depends(require_repository)],
    ) -> list[InsightResponse]:
        if not owner_id:
            raise HTTPException(401, "Требуется аутентификация")
        try:
            return get_insights(repo, owner_id=owner_id)
        except Exception as exc:
            logger.error("Could not load insights")
            raise HTTPException(503, "Не удалось получить отклонения") from exc

    @router.get("/insights/me/history/{indicator_code}", response_model=IndicatorHistoryResponse)
    def indicator_history(
        indicator_code: str,
        owner_id: Annotated[str, Depends(get_owner)],
        repo: Annotated[DocumentRepository, Depends(require_repository)],
        unit: Annotated[str, Query(min_length=1, max_length=32)],
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
        offset: Annotated[int, Query(ge=0, le=2_147_483_647)] = 0,
    ) -> IndicatorHistoryResponse:
        if not owner_id:
            raise HTTPException(401, "Требуется аутентификация")
        code = indicator_code.strip()
        unit = unit.strip()
        if not code or len(code) > 64 or not unit or "\x00" in code + unit:
            raise HTTPException(422, "Укажите код показателя и единицу измерения")
        code = code if code.startswith("manual_") else code.upper()
        try:
            rows, total = repo.list_indicator_history(
                owner_id=owner_id, indicator_code=code, unit=unit, limit=limit, offset=offset,
            )
            return IndicatorHistoryResponse(
                items=describe_results(repo, rows), total=total, limit=limit, offset=offset,
            )
        except SQLAlchemyError as exc:
            raise HTTPException(503, "История показателя недоступна") from exc

    @router.get(
        "/documents/{document_id}/results/{result_id}/explanation",
        response_model=ResultExplanationResponse,
    )
    def result_explanation(
        document_id: UUID,
        result_id: UUID,
        owner_id: Annotated[str, Depends(get_owner)],
        repo: Annotated[DocumentRepository, Depends(require_repository)],
    ) -> ResultExplanationResponse:
        if not owner_id:
            raise HTTPException(401, "Требуется аутентификация")
        try:
            results = repo.get_document_results(document_id=document_id, owner_id=owner_id)
            for row in results or ():
                if str(row["id"]) == str(result_id):
                    return explain_result(describe_results(repo, [row])[0])
        except SQLAlchemyError as exc:
            raise HTTPException(503, "Объяснение показателя недоступно") from exc
        raise HTTPException(404, "Результат не найден")

    def document_validity(document: dict) -> tuple[ValidityStatus, date | None]:
        rule = None
        if get_validity_rule is not None:
            rule = get_validity_rule(document.get("document_type", "oak"))
        warning_days = DEFAULT_WARNING_DAYS
        if rule is not None and rule.get("warning_days") is not None:
            warning_days = rule["warning_days"]
        return calculate_validity(
            date_issued=document.get("date_issued"),
            expires_at=document.get("expires_at"),
            validity_days=rule.get("validity_days") if rule is not None else None,
            warning_days=warning_days,
            expires_at_required=bool(rule.get("expires_at_required")) if rule is not None else False,
        )

    @router.get("/documents", response_model=DocumentListResponse)
    def list_documents(
        owner_id: Annotated[str, Depends(get_owner)],
        repo: Annotated[DocumentRepository, Depends(require_repository)],
        limit: int = Query(50, ge=1, le=100),
        offset: int = Query(0, ge=0),
    ) -> DocumentListResponse:
        docs, total = repo.list_documents(owner_id=owner_id, limit=limit, offset=offset)

        items: list[DocumentItem] = []
        for d in docs:
            doc_id = d["id"]
            if d.get("parse_status") == "processing":
                expire_stale_processing(repo, document_id=doc_id, owner_id=owner_id)
                refreshed = repo.get_document(document_id=doc_id, owner_id=owner_id)
                if refreshed:
                    d = refreshed

            v_status, exp_date = document_validity(d)
            item_data = dict(d)
            item_data["validity_status"] = v_status
            if exp_date is not None and not item_data.get("expires_at"):
                item_data["expires_at"] = exp_date

            items.append(DocumentItem(**item_data))

        return DocumentListResponse(items=items, total=total, limit=limit, offset=offset)

    @router.get("/documents/{document_id}", response_model=DocumentItem)
    def get_document(
        document_id: UUID,
        owner_id: Annotated[str, Depends(get_owner)],
        repo: Annotated[DocumentRepository, Depends(require_repository)],
    ) -> DocumentItem:
        expire_stale_processing(repo, document_id=document_id, owner_id=owner_id)
        doc = repo.get_document(document_id=document_id, owner_id=owner_id)
        if not doc:
            raise HTTPException(404, "Документ не найден или недоступен")

        v_status, exp_date = document_validity(doc)
        item_data = dict(doc)
        item_data["validity_status"] = v_status
        if exp_date is not None and not item_data.get("expires_at"):
            item_data["expires_at"] = exp_date

        return DocumentItem(**item_data)

    @router.get("/documents/{document_id}/results", response_model=list[LabResultResponse])
    def get_document_results(
        document_id: UUID,
        owner_id: Annotated[str, Depends(get_owner)],
        repo: Annotated[DocumentRepository, Depends(require_repository)],
    ) -> list[LabResultResponse]:
        doc = repo.get_document(document_id=document_id, owner_id=owner_id)
        if not doc:
            raise HTTPException(404, "Документ не найден или недоступен")

        results = repo.get_document_results(document_id=document_id, owner_id=owner_id)
        if results is None:
            raise HTTPException(404, "Документ не найден или недоступен")

        return [LabResultResponse(**r) for r in results]

    @router.put("/lab-results/{result_id}", response_model=LabResultResponse)
    def update_lab_result(
        result_id: UUID,
        updates: LabResultUpdate,
        owner_id: Annotated[str, Depends(get_owner)],
        repo: Annotated[DocumentRepository, Depends(require_repository)],
    ) -> LabResultResponse:
        update_dict = updates.model_dump(exclude_unset=True)

        r_min = update_dict.get("ref_min")
        r_max = update_dict.get("ref_max")
        if r_min is not None and r_max is not None and r_min > r_max:
            raise HTTPException(
                422, "Нижняя граница референса должна быть меньше или равна верхней (ref_min <= ref_max)"
            )
        if (
            {"ref_min", "ref_max", "ref_sex"} & update_dict.keys()
            and "ref_text" not in update_dict
        ):
            update_dict["ref_text"] = None

        updated = repo.update_lab_result(
            result_id=result_id,
            owner_id=owner_id,
            updates=update_dict,
        )
        if not updated:
            raise HTTPException(404, "Результат анализа не найден или недоступен")

        return LabResultResponse(**updated)

    @router.post("/documents/{document_id}/confirm", response_model=ConfirmResponse)
    def confirm_document(
        document_id: UUID,
        owner_id: Annotated[str, Depends(get_owner)],
        repo: Annotated[DocumentRepository, Depends(require_repository)],
    ) -> ConfirmResponse:
        doc = repo.get_document(document_id=document_id, owner_id=owner_id)
        if not doc:
            raise HTTPException(404, "Документ не найден или недоступен")

        count = repo.confirm_document_results(document_id=document_id, owner_id=owner_id)
        if count is None:
            raise HTTPException(404, "Документ не найден или недоступен")

        return ConfirmResponse(document_id=document_id, confirmed_count=count)

    @router.post("/documents/{document_id}/results", response_model=LabResultResponse, status_code=201)
    def add_manual_result(
        document_id: UUID,
        data: LabResultManualCreate,
        owner_id: Annotated[str, Depends(get_owner)],
        repo: Annotated[DocumentRepository, Depends(require_repository)],
    ) -> LabResultResponse:
        doc = repo.get_document(document_id=document_id, owner_id=owner_id)
        if not doc:
            raise HTTPException(404, "Документ не найден или недоступен")

        if data.ref_min is not None and data.ref_max is not None and data.ref_min > data.ref_max:
            raise HTTPException(
                422, "Нижняя граница референса должна быть меньше или равна верхней (ref_min <= ref_max)"
            )

        res = repo.add_manual_result(
            document_id=document_id,
            owner_id=owner_id,
            result_data=data.model_dump(),
        )
        if res == "duplicate":
            raise HTTPException(409, f"Показатель {data.indicator_code} уже существует в документе")
        if not res:
            raise HTTPException(404, "Документ не найден или недоступен")

        return LabResultResponse(**res)

    @router.delete("/documents/{document_id}", status_code=204)
    def delete_document(
        document_id: UUID,
        owner_id: Annotated[str, Depends(get_owner)],
        repo: Annotated[DocumentRepository, Depends(require_repository)],
        storage: Annotated[FileStorage | None, Depends(get_storage)],
        audit: Annotated[AuditLog | None, Depends(get_audit)],
    ) -> Response:
        doc = repo.get_document(document_id=document_id, owner_id=owner_id)
        if not doc:
            raise HTTPException(404, "Документ не найден или недоступен")

        object_key = doc.get("file_key") or f"documents/{document_id}.pdf"
        if storage is not None:
            try:
                storage.remove(object_key)
            except Exception as exc:
                logger.error("Failed to remove file from MinIO: %s", exc)
                raise HTTPException(503, "Сбой удаления файла из хранилища") from exc

        deleted_key = repo.delete_document(document_id=document_id, owner_id=owner_id)
        if deleted_key is None:
            raise HTTPException(404, "Документ не найден или недоступен")

        if audit is not None:
            try:
                audit.record(
                    action="document_deleted",
                    outcome="success",
                    actor_id=owner_id,
                    document_id=document_id,
                )
            except Exception:
                logger.error("Failed to write audit log for document deletion")

        return Response(status_code=204)

    @router.delete("/me", status_code=204)
    def delete_account(
        owner_id: Annotated[str, Depends(get_owner)],
        repo: Annotated[DocumentRepository, Depends(require_repository)],
        storage: Annotated[FileStorage | None, Depends(get_storage)],
        audit: Annotated[AuditLog | None, Depends(get_audit)],
    ) -> Response:
        keys_to_delete = repo.delete_account(owner_id=owner_id)
        if keys_to_delete is None:
            raise HTTPException(404, "Пользователь не найден")

        if storage is not None:
            for k in keys_to_delete:
                try:
                    storage.remove(k)
                except Exception as exc:
                    logger.warning("Could not delete file %s during account deletion: %s", k, exc)

        repo.anonymize_audit_log(owner_id=owner_id)

        if audit is not None:
            try:
                audit.record(
                    action="account_deleted",
                    outcome="success",
                    actor_id=None,
                    document_id=None,
                )
            except Exception:
                logger.error("Failed to write audit log for account deletion")

        return Response(status_code=204)

    def load_and_validate_conspect_data(
        document_ids: list[UUID],
        owner_id: str,
        repo: DocumentRepository,
    ) -> tuple[list[dict], list[dict], list[dict]]:
        if not document_ids:
            raise HTTPException(422, "Не переданы идентификаторы документов")
        if len(document_ids) > 20:
            raise HTTPException(422, "Передано более 20 идентификаторов документов (максимум 20)")

        docs: list[dict] = []
        all_results: list[dict] = []
        confirmed_count = 0

        for doc_id in document_ids:
            expire_stale_processing(repo, document_id=doc_id, owner_id=owner_id)
            d = repo.get_document(document_id=doc_id, owner_id=owner_id)
            if not d:
                raise HTTPException(
                    404, f"Документ {doc_id} не найден или принадлежит другому пользователю"
                )

            v_status, exp_date = document_validity(d)
            d_copy = dict(d)
            d_copy["validity_status"] = v_status
            if exp_date and not d_copy.get("expires_at"):
                d_copy["expires_at"] = exp_date
            docs.append(d_copy)

            results = repo.get_document_results(document_id=doc_id, owner_id=owner_id) or []
            for r in results:
                if r.get("is_confirmed_by_user"):
                    confirmed_count += 1
                all_results.append(r)

        if confirmed_count == 0:
            raise HTTPException(
                422, "Среди выбранных документов отсутствуют подтверждённые результаты"
            )

        events = repo.get_medical_events(owner_id=owner_id, significant_only=True)
        return docs, all_results, events

    def build_conspect_questions(
        docs: list[dict],
        results: list[dict],
        events: list[dict],
        owner_id: str,
        repo: DocumentRepository,
        audit: AuditLog | None,
        consent: bool,
    ) -> tuple[list[DoctorQuestionResponse], str]:
        rules = load_deficiency_rules(repo, results)
        failures: set[str] = set()
        refine = qwen.for_conspect(
            owner_id=owner_id, audit=audit, on_failure=failures.add,
        ) if consent and qwen else None
        questions = generate_questions(
            documents=docs, results=results, medical_events=events, rules_by_code=rules,
            refine_question=refine,
        )
        if not consent:
            status = "consent_required"
        elif not qwen:
            status = "disabled"
        elif "qwen_unavailable" in failures:
            status = "unavailable"
        elif failures:
            status = "rejected"
        elif any(question.generated_by == "qwen" for question in questions):
            status = "used"
        else:
            status = "not_applicable"
        return questions, status

    @router.get(
        "/conspect/questions", response_model=list[DoctorQuestionResponse],
        responses={200: {"headers": _QWEN_STATUS_HEADERS}},
    )
    def get_conspect_questions(
        response: Response,
        owner_id: Annotated[str, Depends(get_owner)],
        repo: Annotated[DocumentRepository, Depends(require_repository)],
        audit: Annotated[AuditLog | None, Depends(get_audit)],
        document_ids: list[UUID] = Query(...),
        ai_consent: Annotated[bool, Header(alias="X-External-AI-Consent")] = False,
    ) -> list[DoctorQuestionResponse]:
        docs, all_results, events = load_and_validate_conspect_data(
            document_ids, owner_id, repo
        )
        questions, status = build_conspect_questions(
            docs, all_results, events, owner_id, repo, audit, ai_consent,
        )
        response.headers["X-Qwen-Status"] = status
        response.headers["Cache-Control"] = "private, no-store"
        return questions

    @router.get(
        "/conspect/pdf", response_class=Response,
        responses={200: {
            "headers": _QWEN_STATUS_HEADERS,
            "content": {"application/pdf": {"schema": {"type": "string", "format": "binary"}}},
        }},
    )
    def get_conspect_pdf(
        owner_id: Annotated[str, Depends(get_owner)],
        repo: Annotated[DocumentRepository, Depends(require_repository)],
        audit: Annotated[AuditLog | None, Depends(get_audit)],
        document_ids: list[UUID] = Query(...),
        ai_consent: Annotated[bool, Header(alias="X-External-AI-Consent")] = False,
    ) -> Response:
        docs, all_results, events = load_and_validate_conspect_data(
            document_ids, owner_id, repo
        )
        questions, status = build_conspect_questions(
            docs, all_results, events, owner_id, repo, audit, ai_consent,
        )
        pdf_bytes = render_conspect_pdf(
            documents=docs,
            results=all_results,
            medical_events=events,
            questions=questions,
        )
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={
                "Content-Disposition": 'inline; filename="conspect.pdf"',
                "X-Qwen-Status": status, "Cache-Control": "private, no-store",
            },
        )

    return router
