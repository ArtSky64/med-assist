from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from threading import Lock
from time import monotonic
from typing import Literal
from uuid import UUID


class RateLimiter:
    def __init__(self, limit: int, window_seconds: int, clock=monotonic):
        if limit <= 0 or window_seconds <= 0:
            raise ValueError("Rate limit and window must be positive")
        self.limit = limit
        self.window = window_seconds
        self.clock = clock
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = Lock()

    def allow(self, key: str) -> bool:
        with self._lock:
            now = self.clock()
            cutoff = now - self.window
            while self._hits and next(iter(self._hits.values()))[-1] <= cutoff:
                self._hits.popitem(last=False)
            hits = self._hits.setdefault(key, deque())
            while hits and hits[0] <= cutoff:
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(now)
            self._hits.move_to_end(key)
            return True


AuditAction = Literal[
    "login", "document_uploaded", "document_deleted", "account_deleted",
    "qwen_output_rejected", "qwen_unavailable", "parse_timeout",
    "parse_result_discarded_after_delete",
]
AuditOutcome = Literal["success", "failed", "timeout"]


@dataclass(frozen=True, slots=True)
class AuditEvent:
    action: AuditAction
    outcome: AuditOutcome
    actor_id: str | None
    document_id: UUID | None
    occurred_at: datetime


class AuditLog:
    def __init__(self, write: Callable[[AuditEvent], None]):
        self._write = write

    def record(
        self, action: AuditAction, outcome: AuditOutcome,
        actor_id: str | None, document_id: UUID | None = None,
    ) -> None:
        self._write(AuditEvent(action, outcome, actor_id, document_id, datetime.now(timezone.utc)))
