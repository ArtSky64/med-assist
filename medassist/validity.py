from datetime import date, timedelta

from medassist.schemas import ValidityStatus

DEFAULT_VALIDITY_DAYS = 14
DEFAULT_WARNING_DAYS = 3


def calculate_validity(
    *,
    date_issued: date | None = None,
    expires_at: date | None = None,
    today: date | None = None,
    validity_days: int = DEFAULT_VALIDITY_DAYS,
    warning_days: int = DEFAULT_WARNING_DAYS,
) -> tuple[ValidityStatus, date | None]:
    today = today or date.today()

    eff_expires_at = expires_at
    if eff_expires_at is None and date_issued is not None and validity_days > 0:
        eff_expires_at = date_issued + timedelta(days=validity_days)

    if eff_expires_at is None:
        return "unknown", None

    warning_threshold = eff_expires_at - timedelta(days=warning_days)
    if today > eff_expires_at:
        return "expired", eff_expires_at
    if today >= warning_threshold:
        return "expiring", eff_expires_at
    return "valid", eff_expires_at
