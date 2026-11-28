from datetime import date, timedelta

from medassist.schemas import ValidityStatus

DEFAULT_WARNING_DAYS = 0


def calculate_validity(
    *,
    date_issued: date | None = None,
    expires_at: date | None = None,
    today: date | None = None,
    validity_days: int | None = None,
    warning_days: int = DEFAULT_WARNING_DAYS,
    expires_at_required: bool = False,
) -> tuple[ValidityStatus, date | None]:
    if validity_days is not None and validity_days < 0:
        raise ValueError("validity_days must be non-negative or None")
    if warning_days < 0:
        raise ValueError("warning_days must be non-negative")

    today = today or date.today()

    effective_expires_at = expires_at
    if effective_expires_at is None and expires_at_required:
        return "unknown", None
    if (
        effective_expires_at is None
        and date_issued is not None
        and validity_days
    ):
        effective_expires_at = date_issued + timedelta(days=validity_days)

    if effective_expires_at is None:
        return "unknown", None

    warning_threshold = effective_expires_at - timedelta(days=warning_days)
    if today > effective_expires_at:
        return "expired", effective_expires_at
    if today >= warning_threshold:
        return "expiring", effective_expires_at
    return "valid", effective_expires_at
