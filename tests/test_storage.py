from unittest.mock import Mock

from medassist.config import Settings
from medassist.integration import MinioStorage


def test_minio_adapter_creates_private_bucket_and_passes_pdf(monkeypatch):
    client = Mock()
    client.bucket_exists.return_value = False
    monkeypatch.setattr("medassist.integration.Minio", Mock(return_value=client))
    settings = Settings(_env_file=None, minio_bucket="test-private")
    storage = MinioStorage(settings)
    storage.put("test.pdf", b"%PDF-test")
    client.make_bucket.assert_called_once_with("test-private")
    bucket, key, stream, length = client.put_object.call_args.args
    assert (bucket, key, stream.read(), length) == ("test-private", "test.pdf", b"%PDF-test", 9)
    assert client.put_object.call_args.kwargs == {"content_type": "application/pdf"}
    client.set_bucket_policy.assert_not_called()
    storage.remove("test.pdf")
    client.remove_object.assert_called_once_with("test-private", "test.pdf")
