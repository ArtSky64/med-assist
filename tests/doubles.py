from datetime import datetime, timezone
from uuid import UUID

from medassist.schemas import ParseResult


class MemoryStorage:
    def __init__(self):
        self.objects: dict[str, bytes] = {}

    def put(self, key, content):
        self.objects[key] = content

    def remove(self, key):
        self.objects.pop(key, None)


class MemoryDocuments:
    def __init__(self):
        self.owners = {"owner"}
        self.docs: dict[UUID, dict] = {}
        self.results: dict[tuple[UUID, str], object] = {}
        self.finishes: list[ParseResult | None] = []

    def create_processing(
        self, *, document_id, owner_id, object_key, template, measured_at,
        file_name, file_size_bytes,
    ):
        if owner_id not in self.owners:
            return False
        self.docs[document_id] = {
            "owner_id": owner_id, "object_key": object_key, "status": "processing",
            "template": template, "measured_at": measured_at,
            "file_name": file_name, "file_size_bytes": file_size_bytes,
            "created_at": datetime.now(timezone.utc),
        }
        return True

    def finish(self, *, document_id, owner_id, result, error_code=None, stale_before=None):
        self.finishes.append(result)
        doc = self.docs.get(document_id)
        if owner_id not in self.owners or doc is None:
            return "deleted"
        if (
            doc["owner_id"] != owner_id or doc["status"] != "processing"
            or (stale_before is not None and doc["created_at"] >= stale_before)
        ):
            return False
        if result:
            for row in result.results:
                self.results[document_id, row.indicator_code] = row
        doc["status"] = result.status if result else "failed"
        doc["parse_error_code"] = result.parse_error_code if result else error_code
        return True
