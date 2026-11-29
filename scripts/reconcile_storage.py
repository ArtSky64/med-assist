"""Report document/object inconsistencies without modifying PostgreSQL or MinIO."""
import json

from sqlalchemy import text

from medassist.config import get_settings, make_session_factory
from medassist.integration import MinioStorage


def reconcile(documents, objects):
    indexed = {item.object_name: item.size for item in objects}
    references = {row["file_key"] for row in documents}
    return {
        "missing_objects": [str(row["id"]) for row in documents if row["file_key"] not in indexed],
        "size_mismatches": [
            str(row["id"]) for row in documents
            if row["file_key"] in indexed and indexed[row["file_key"]] != row["file_size_bytes"]
        ],
        "unassociated_objects": sorted(indexed.keys() - references),
        "document_count": len(documents),
        "object_count": len(indexed),
    }


def main():
    settings = get_settings()
    storage = MinioStorage(settings)
    # Missing buckets and connectivity errors are failures, never an empty successful report.
    try:
        with make_session_factory(settings)() as session:
            documents = session.execute(text(
                "SELECT id, file_key, file_size_bytes FROM documents"
            )).mappings().all()
        objects = list(storage.client.list_objects(storage.bucket, recursive=True))
        report = reconcile(documents, objects)
    except Exception:
        raise SystemExit("Could not read database and storage inventories") from None
    print(json.dumps(report, indent=2))
    if any(report[name] for name in (
        "missing_objects", "size_mismatches", "unassociated_objects",
    )):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
