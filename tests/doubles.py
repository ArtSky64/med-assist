from datetime import datetime, timezone
from typing import Literal
from uuid import UUID, uuid4

from medassist.schemas import ParseResult


class MemoryStorage:
    def __init__(self):
        self.objects: dict[str, bytes] = {}

    def put(self, key: str, content: bytes) -> None:
        self.objects[key] = content

    def remove(self, key: str) -> None:
        self.objects.pop(key, None)

    def ping(self) -> None:
        return None


class MemoryDocuments:
    def __init__(self):
        self.owners: set[str] = {"owner"}
        self.docs: dict[UUID, dict] = {}
        self.results: dict[tuple[UUID, str], dict] = {}
        self.result_id_map: dict[UUID, tuple[UUID, str]] = {}
        self.medical_events: list[dict] = []
        self.doctor_questions: list[dict] = []
        self.deficiency_rules: list[dict] = []
        self.finishes: list[ParseResult | None] = []

    def create_processing(
        self, *, document_id: UUID, owner_id: str, object_key: str, template, measured_at,
        file_name: str, file_size_bytes: int,
    ) -> bool:
        if owner_id not in self.owners:
            return False
        now = datetime.now(timezone.utc)
        self.docs[document_id] = {
            "id": document_id,
            "owner_id": owner_id,
            "object_key": object_key,
            "status": "processing",
            "parse_status": "processing",
            "document_type": "oak",
            "title": file_name,
            "file_name": file_name,
            "file_size_bytes": file_size_bytes,
            "mime_type": "application/pdf",
            "template": template,
            "measured_at": measured_at,
            "date_issued": measured_at.date() if isinstance(measured_at, datetime) else measured_at,
            "expires_at": None,
            "parse_error_code": None,
            "parse_warnings": [],
            "created_at": now,
            "updated_at": now,
        }
        return True

    def finish(
        self, *, document_id: UUID, owner_id: str, result: ParseResult | None,
        error_code: str | None = None, stale_before: datetime | None = None,
    ) -> bool | Literal["deleted"]:
        self.finishes.append(result)
        doc = self.docs.get(document_id)
        if owner_id not in self.owners or doc is None:
            return "deleted"
        status = doc.get("status", doc.get("parse_status", "pending"))
        if (
            doc.get("owner_id") != owner_id or status != "processing"
            or (stale_before is not None and doc.get("created_at") and doc["created_at"] >= stale_before)
        ):
            return False
        now = datetime.now(timezone.utc)
        if result:
            for row in result.results:
                res_id = uuid4()
                row_dict = row.model_dump() if hasattr(row, "model_dump") else dict(row)
                row_dict["id"] = res_id
                row_dict["document_id"] = document_id
                row_dict["created_at"] = now
                row_dict["updated_at"] = now
                self.results[document_id, row.indicator_code] = row_dict
                self.result_id_map[res_id] = (document_id, row.indicator_code)
            doc["parse_warnings"] = [
                w.model_dump() if hasattr(w, "model_dump") else dict(w) for w in result.warnings
            ]
        doc["status"] = result.status if result else "failed"
        doc["parse_status"] = doc["status"]
        doc["parse_error_code"] = result.parse_error_code if result else error_code
        doc["updated_at"] = now
        return True

    def list_documents(
        self, *, owner_id: str, limit: int = 50, offset: int = 0,
    ) -> tuple[list[dict], int]:
        user_docs = [
            self._format_doc(d) for d in self.docs.values() if d.get("owner_id") == owner_id
        ]
        user_docs.sort(key=lambda d: d["created_at"], reverse=True)
        return user_docs[offset : offset + limit], len(user_docs)

    def get_document(self, *, document_id: UUID, owner_id: str) -> dict | None:
        doc = self.docs.get(document_id)
        if not doc or doc.get("owner_id") != owner_id:
            return None
        return self._format_doc(doc)

    def get_document_results(self, *, document_id: UUID, owner_id: str) -> list[dict] | None:
        doc = self.docs.get(document_id)
        if not doc or doc.get("owner_id") != owner_id:
            return None
        return [
            dict(r) for (d_id, _), r in self.results.items() if d_id == document_id
        ]

    def list_confirmed_results(self, *, owner_id: str) -> list[dict]:
        return [
            dict(row) for (document_id, _), row in self.results.items()
            if self.docs.get(document_id, {}).get("owner_id") == owner_id
            and row.get("is_confirmed_by_user") is True
        ]

    def list_deficiency_rules(self, *, indicator_codes: set[str]) -> list[dict]:
        return [
            dict(rule) for rule in self.deficiency_rules
            if rule["indicator_code"] in indicator_codes and rule.get("is_active", True)
        ]

    def list_indicator_history(self, *, owner_id, indicator_code, unit, limit, offset):
        rows = [
            row for row in self.list_confirmed_results(owner_id=owner_id)
            if row["indicator_code"] == indicator_code and (row.get("unit") or "").strip() == unit
            and row.get("value") is not None and row.get("measured_at") is not None
        ]
        rows.sort(key=lambda row: (row["measured_at"], row["id"]))
        return rows[offset:offset + limit], len(rows)

    def get_validity_rule(self, document_type: str) -> dict | None:
        return None

    def update_lab_result(
        self, *, result_id: UUID, owner_id: str, updates: dict,
    ) -> dict | None:
        key = self.result_id_map.get(result_id)
        if not key:
            return None
        doc_id, _ = key
        doc = self.docs.get(doc_id)
        if not doc or doc.get("owner_id") != owner_id:
            return None
        res = self.results.get(key)
        if not res:
            return None
        res.update(updates)
        res["is_confirmed_by_user"] = False
        res["updated_at"] = datetime.now(timezone.utc)
        return dict(res)

    def confirm_document_results(self, *, document_id: UUID, owner_id: str) -> int | None:
        doc = self.docs.get(document_id)
        if not doc or doc.get("owner_id") != owner_id:
            return None
        now = datetime.now(timezone.utc)
        count = 0
        for (d_id, _), r in self.results.items():
            if d_id == document_id:
                r["is_confirmed_by_user"] = True
                r["needs_review"] = False
                r["updated_at"] = now
                count += 1
        return count

    def add_manual_result(
        self, *, document_id: UUID, owner_id: str, result_data: dict,
    ) -> dict | None | Literal["duplicate"]:
        doc = self.docs.get(document_id)
        if not doc or doc.get("owner_id") != owner_id:
            return None
        code = result_data["indicator_code"]
        if (document_id, code) in self.results:
            return "duplicate"

        now = datetime.now(timezone.utc)
        res_id = uuid4()
        new_row = {
            "id": res_id,
            "document_id": document_id,
            "indicator_code": code,
            "raw_value": result_data.get("raw_value"),
            "value": result_data.get("value"),
            "unit": result_data.get("unit"),
            "ref_min": result_data.get("ref_min"),
            "ref_max": result_data.get("ref_max"),
            "ref_text": result_data.get("ref_text"),
            "ref_sex": result_data.get("ref_sex"),
            "measured_at": result_data.get("measured_at") or doc.get("date_issued"),
            "parse_confidence": None,
            "needs_review": True,
            "is_confirmed_by_user": False,
            "source": "manual",
            "created_at": now,
            "updated_at": now,
        }
        self.results[document_id, code] = new_row
        self.result_id_map[res_id] = (document_id, code)
        return dict(new_row)

    def delete_document(self, *, document_id: UUID, owner_id: str) -> str | None:
        doc = self.docs.get(document_id)
        if not doc or doc.get("owner_id") != owner_id:
            return None
        object_key = doc.get("object_key")
        self.docs.pop(document_id, None)

        keys_to_remove = [k for k in self.results if k[0] == document_id]
        for k in keys_to_remove:
            row = self.results.pop(k, None)
            if row and "id" in row:
                self.result_id_map.pop(row["id"], None)

        for q in self.doctor_questions:
            if q.get("document_id") == document_id:
                q["document_id"] = None

        return object_key

    def delete_account(self, *, owner_id: str) -> list[str] | None:
        if owner_id not in self.owners:
            return None

        keys: list[str] = []
        doc_ids_to_remove = [
            d_id for d_id, d in self.docs.items() if d.get("owner_id") == owner_id
        ]
        for d_id in doc_ids_to_remove:
            k = self.delete_document(document_id=d_id, owner_id=owner_id)
            if k:
                keys.append(k)

        self.medical_events = [e for e in self.medical_events if e.get("user_id") != owner_id]
        self.doctor_questions = [q for q in self.doctor_questions if q.get("user_id") != owner_id]
        self.owners.remove(owner_id)
        return keys

    def get_medical_events(
        self, *, owner_id: str, significant_only: bool = False,
    ) -> list[dict]:
        events = [e for e in self.medical_events if e.get("user_id") == owner_id]
        if significant_only:
            events = [e for e in events if e.get("is_significant")]
        return events

    def get_questions_for_documents(
        self, *, owner_id: str, document_ids: list[UUID],
    ) -> list[dict]:
        target_ids = set(document_ids)
        return [
            q for q in self.doctor_questions
            if q.get("user_id") == owner_id and q.get("document_id") in target_ids
        ]

    def save_doctor_questions(self, *, owner_id: str, questions: list[dict]) -> None:
        for q in questions:
            item = dict(q)
            item["user_id"] = owner_id
            self.doctor_questions.append(item)

    def anonymize_audit_log(self, *, owner_id: str) -> None:
        pass

    def _format_doc(self, d: dict) -> dict:
        doc = dict(d)
        doc["id"] = d.get("id") or d.get("document_id")
        doc["parse_status"] = d.get("parse_status") or d.get("status") or "pending"
        doc["document_type"] = d.get("document_type") or "oak"
        doc["file_name"] = d.get("file_name") or "document.pdf"
        doc["file_size_bytes"] = d.get("file_size_bytes") or 0
        doc["mime_type"] = d.get("mime_type") or "application/pdf"
        doc["parse_warnings"] = d.get("parse_warnings") or []
        doc["title"] = d.get("title") or doc["file_name"]
        return doc
