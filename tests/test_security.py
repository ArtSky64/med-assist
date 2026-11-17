from uuid import uuid4

from medassist.security import AuditLog, RateLimiter


def test_rate_limit_key_isolation_and_window():
    now = 0
    limiter = RateLimiter(2, 60, lambda: now)
    assert limiter.allow("first")
    now = 30
    assert limiter.allow("first")
    assert not limiter.allow("first")
    assert limiter.allow("second")
    now = 60
    assert limiter.allow("first")
    assert not limiter.allow("first")
    now = 90
    assert limiter.allow("third")
    assert "second" not in limiter._hits


def test_audit_records_only_event_metadata():
    events = []
    doc = uuid4()
    AuditLog(events.append).record("document_uploaded", "success", "owner", doc)
    event, = events
    assert (event.action, event.outcome, event.actor_id, event.document_id) == (
        "document_uploaded", "success", "owner", doc,
    )
    assert event.occurred_at.utcoffset().total_seconds() == 0
