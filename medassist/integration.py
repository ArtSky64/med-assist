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
