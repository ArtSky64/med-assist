from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from typing import Literal, Protocol
from uuid import UUID

from minio import Minio
from minio.error import S3Error
from urllib3 import PoolManager, Retry, Timeout

from medassist.config import Settings
from medassist.schemas import ParseResult, Template


class DocumentRepository(Protocol):
    def create_processing(
        self, *, document_id: UUID, owner_id: str, object_key: str,
        file_name: str, file_size_bytes: int,
        template: Template | None, measured_at: date | datetime | None,
    ) -> bool:
        """Commit a processing document for an existing owner. False means owner gone."""

    def finish(
        self, *, document_id: UUID, owner_id: str, result: ParseResult | None,
        error_code: str | None = None,
        stale_before: datetime | None = None,
    ) -> bool | Literal["deleted"]:
        """Atomically guard owner and processing status, upsert and finalize.

        A None result marks failure without rows and saves error_code.
        False means the guarded write did not apply.
        Return "deleted" if the owner or document is gone.
        If stale_before is set, also require created_at < stale_before in the same write.
        """

    def list_documents(
        self, *, owner_id: str, limit: int = 50, offset: int = 0,
    ) -> tuple[list[dict], int]:
        ...

    def get_document(self, *, document_id: UUID, owner_id: str) -> dict | None:
        ...

    def get_document_results(self, *, document_id: UUID, owner_id: str) -> list[dict] | None:
        ...

    def list_confirmed_results(self, *, owner_id: str) -> list[dict]:
        """Return confirmed results joined to documents owned by owner_id."""
        ...

    def list_indicator_history(
        self, *, owner_id: str, indicator_code: str, unit: str, limit: int, offset: int,
    ) -> tuple[list[dict], int]:
        """Return a chronologically ordered page of dated, comparable measurements."""
        ...

    def list_deficiency_rules(self, *, indicator_codes: set[str]) -> list[dict]:
        """Return active rules for the requested codes in stable priority order."""
        ...

    def get_validity_rule(self, document_type: str) -> dict | None:
        """Active server-side validity rule for a document type."""

    def update_lab_result(
        self, *, result_id: UUID, owner_id: str, updates: dict,
    ) -> dict | None:
        ...

    def confirm_document_results(self, *, document_id: UUID, owner_id: str) -> int | None:
        ...

    def add_manual_result(
        self, *, document_id: UUID, owner_id: str, result_data: dict,
    ) -> dict | None | Literal["duplicate"]:
        ...

    def delete_document(self, *, document_id: UUID, owner_id: str) -> str | None:
        ...

    def delete_account(self, *, owner_id: str) -> list[str] | None:
        ...

    def get_medical_events(
        self, *, owner_id: str, significant_only: bool = False,
    ) -> list[dict]:
        ...

    def get_questions_for_documents(
        self, *, owner_id: str, document_ids: list[UUID],
    ) -> list[dict]:
        ...

    def save_doctor_questions(self, *, owner_id: str, questions: list[dict]) -> None:
        ...

    def anonymize_audit_log(self, *, owner_id: str) -> None:
        ...


def expire_stale_processing(
    repository: DocumentRepository, *, document_id: UUID, owner_id: str,
    now: datetime | None = None,
) -> bool:
    """Called by document reads. The repository applies the age guard atomically."""
    cutoff = (now if now is not None else datetime.now(timezone.utc)) - timedelta(hours=1)
    return repository.finish(
        document_id=document_id, owner_id=owner_id, result=None,
        error_code="PARSE_STALE", stale_before=cutoff,
    ) is True


class FileStorage(Protocol):
    def put(self, key: str, content: bytes) -> None: ...
    def remove(self, key: str) -> None: ...
    def ping(self) -> None:
        """Check that the storage backend is reachable."""


class MinioStorage:
    def __init__(self, settings: Settings):
        self.bucket = settings.minio_bucket
        self.client = Minio(
            settings.minio_endpoint,
            access_key=settings.minio_root_user,
            secret_key=settings.minio_root_password.get_secret_value(),
            secure=settings.minio_secure,
            http_client=PoolManager(
                timeout=Timeout(connect=3, read=10), retries=Retry(total=0),
            ),
        )

    def put(self, key: str, content: bytes) -> None:
        if not self.client.bucket_exists(self.bucket):
            try:
                self.client.make_bucket(self.bucket)
            except S3Error as exc:
                if exc.code != "BucketAlreadyOwnedByYou":
                    raise
        self.client.put_object(
            self.bucket, key, BytesIO(content), len(content), content_type="application/pdf",
        )

    def remove(self, key: str) -> None:
        self.client.remove_object(self.bucket, key)

    def ping(self) -> None:
        self.client.bucket_exists(self.bucket)
