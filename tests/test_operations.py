import json
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

from scripts.backup import digest, restore, verify
from scripts.check_https import check
from scripts.reconcile_storage import reconcile


def test_reconciliation_reports_all_failure_types_without_modification():
    docs = [
        {"id": "missing", "file_key": "missing.pdf", "file_size_bytes": 10},
        {"id": "size", "file_key": "size.pdf", "file_size_bytes": 10},
        {"id": "ok", "file_key": "ok.pdf", "file_size_bytes": 10},
    ]
    objects = [SimpleNamespace(object_name=key, size=size) for key, size in
               [("size.pdf", 9), ("ok.pdf", 10), ("orphan.pdf", 4)]]
    result = reconcile(docs, objects)
    assert result == {
        "missing_objects": ["missing"], "size_mismatches": ["size"],
        "unassociated_objects": ["orphan.pdf"], "document_count": 3, "object_count": 3,
    }
    assert len(docs) == len(objects) == 3


def test_restore_rejects_corruption_before_calling_docker(tmp_path, monkeypatch):
    entries = {}
    for service in ("postgres", "minio"):
        path = tmp_path / f"{service}.tar"
        path.write_bytes(b"synthetic archive")
        entries[service] = {"file": path.name, "sha256": digest(path)}
    (tmp_path / "manifest.json").write_text(json.dumps({
        "format": 1, "complete": True, "services": entries,
    }))
    verify(tmp_path)
    (tmp_path / "postgres.tar").write_bytes(b"damaged")
    monkeypatch.setattr("scripts.backup.docker", lambda *args: pytest.fail("Docker called"))
    with pytest.raises(ValueError, match="checksum"):
        restore("new-project", tmp_path)


def test_restore_refuses_an_existing_project_before_writing(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr("scripts.backup.verify", lambda path: {})

    def existing_project(*args):
        calls.append(args)
        return "existing-container"

    monkeypatch.setattr("scripts.backup.docker", existing_project)
    with pytest.raises(ValueError, match="new Docker Compose project"):
        restore("existing", tmp_path)
    assert len(calls) == 1
    assert calls[0][:2] == ("ps", "-a")


@pytest.mark.parametrize("location", [
    "https://example.test/healthz", "http://example.test/healthz",
    "https://another.test/healthz",
])
def test_https_check_requires_same_origin_secure_redirect(monkeypatch, location):
    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    class Opener:
        def open(self, request, **kwargs):
            if request.full_url.startswith("https:"):
                return Response()
            raise HTTPError(request.full_url, 301, "", {"Location": location}, None)

    monkeypatch.setattr("scripts.check_https.build_opener", lambda *args: Opener())
    if location.startswith("https://example.test/"):
        check("https://example.test")
    else:
        with pytest.raises(ValueError, match="another origin"):
            check("https://example.test")
