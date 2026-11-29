from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    UUID as SqlUUID,
)
from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    MetaData,
    String,
    Table,
    Text,
    and_,
    delete,
    func,
    insert,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

metadata = MetaData()

users = Table(
    "users",
    metadata,
    Column("id", SqlUUID(as_uuid=True), primary_key=True),
    Column("email", String(255), nullable=False),
    Column("password_hash", String(255), nullable=False),
    Column("full_name", String(255)),
    Column("phone", String(32)),
    Column("date_of_birth", Date),
    Column("sex", String(16)),
    Column("is_active", Boolean, nullable=False),
    Column("consent_given_at", DateTime(timezone=True), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True)),
)

user_profiles = Table(
    "user_profiles",
    metadata,
    Column("id", SqlUUID(as_uuid=True), primary_key=True),
    Column("user_id", SqlUUID(as_uuid=True), nullable=False),
    Column("blood_type", String(8)),
    Column("allergies", ARRAY(Text), nullable=False),
    Column("chronic_conditions", ARRAY(Text), nullable=False),
    Column("notes", Text),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True)),
)

medical_events = Table(
    "medical_events",
    metadata,
    Column("id", SqlUUID(as_uuid=True), primary_key=True),
    Column("user_id", SqlUUID(as_uuid=True), nullable=False),
    Column("event_type", String(32), nullable=False),
    Column("title", String(255), nullable=False),
    Column("description", Text),
    Column("event_date", Date, nullable=False),
    Column("facility_name", String(255)),
    Column("doctor_name", String(255)),
    Column("is_significant", Boolean, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True)),
)


class DuplicateEmailError(Exception):
    """Raised when the database unique constraint rejects a duplicate email."""


def _as_uuid(value: str | UUID) -> UUID | None:
    if isinstance(value, UUID):
        return value
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        return None


class PostgresIdentityRepository:
    """SQL access for accounts, profiles and owner-scoped medical events."""

    def __init__(self, session_factory: sessionmaker):
        self._sessions = session_factory

    def ping(self) -> None:
        with self._sessions() as session:
            session.execute(text("SELECT 1"))

    def create_user(self, *, email: str, password_hash: str, consent_given_at: datetime) -> dict:
        user_id = uuid4()
        try:
            with self._sessions() as session, session.begin():
                row = session.execute(
                    insert(users)
                    .values(
                        id=user_id,
                        email=email,
                        password_hash=password_hash,
                        is_active=True,
                        consent_given_at=consent_given_at,
                    )
                    .returning(users)
                ).mappings().one()
                session.execute(
                    insert(user_profiles).values(
                        id=uuid4(),
                        user_id=user_id,
                        allergies=[],
                        chronic_conditions=[],
                    )
                )
            return dict(row)
        except IntegrityError as exc:
            diagnostic = getattr(exc.orig, "diag", None)
            constraint = getattr(diagnostic, "constraint_name", None)
            if constraint == "users_email_key":
                raise DuplicateEmailError from exc
            raise

    def get_user_by_email(self, email: str) -> dict | None:
        with self._sessions() as session:
            row = session.execute(
                select(users).where(users.c.email == email)
            ).mappings().one_or_none()
        return dict(row) if row else None

    def get_user_by_id(self, user_id: str | UUID) -> dict | None:
        owner = _as_uuid(user_id)
        if owner is None:
            return None
        with self._sessions() as session:
            row = session.execute(
                select(users).where(users.c.id == owner)
            ).mappings().one_or_none()
        return dict(row) if row else None

    @staticmethod
    def _profile_query(owner: UUID):
        return (
            select(
                user_profiles.c.id.label("id"),
                users.c.id.label("user_id"),
                users.c.email,
                users.c.full_name,
                users.c.phone,
                users.c.date_of_birth,
                users.c.sex,
                user_profiles.c.blood_type,
                user_profiles.c.allergies,
                user_profiles.c.chronic_conditions,
                user_profiles.c.notes,
            )
            .select_from(user_profiles.join(users, user_profiles.c.user_id == users.c.id))
            .where(and_(users.c.id == owner, users.c.is_active.is_(True)))
        )

    def get_profile(self, *, owner_id: str) -> dict | None:
        owner = _as_uuid(owner_id)
        if owner is None:
            return None
        with self._sessions() as session:
            row = session.execute(self._profile_query(owner)).mappings().one_or_none()
        return dict(row) if row else None

    def update_profile(self, *, owner_id: str, updates: dict[str, Any]) -> dict | None:
        owner = _as_uuid(owner_id)
        if owner is None:
            return None

        user_fields = {"full_name", "phone", "date_of_birth", "sex"}
        profile_fields = {"blood_type", "allergies", "chronic_conditions", "notes"}
        user_updates = {key: value for key, value in updates.items() if key in user_fields}
        profile_updates = {
            key: value for key, value in updates.items() if key in profile_fields
        }
        if "allergies" in profile_updates and profile_updates["allergies"] is None:
            profile_updates["allergies"] = []
        if (
            "chronic_conditions" in profile_updates
            and profile_updates["chronic_conditions"] is None
        ):
            profile_updates["chronic_conditions"] = []

        with self._sessions() as session, session.begin():
            active_user = session.scalar(
                select(users.c.id)
                .where(users.c.id == owner, users.c.is_active.is_(True))
                .with_for_update()
            )
            if active_user is None:
                return None
            if user_updates:
                session.execute(update(users).where(users.c.id == owner).values(**user_updates))
            if profile_updates:
                profile_id = session.scalar(
                    select(user_profiles.c.id)
                    .where(user_profiles.c.user_id == owner)
                    .with_for_update()
                )
                if profile_id is None:
                    session.execute(
                        insert(user_profiles).values(
                            id=uuid4(), user_id=owner,
                            allergies=[], chronic_conditions=[], **profile_updates,
                        )
                    )
                else:
                    session.execute(
                        update(user_profiles)
                        .where(user_profiles.c.user_id == owner)
                        .values(**profile_updates)
                    )
            row = session.execute(self._profile_query(owner)).mappings().one_or_none()
            return dict(row) if row else None

    def list_medical_events(
        self, *, owner_id: str, limit: int, offset: int, event_type: str | None = None,
    ) -> tuple[list[dict], int]:
        owner = _as_uuid(owner_id)
        if owner is None:
            return [], 0
        filters = [medical_events.c.user_id == owner]
        if event_type is not None:
            filters.append(medical_events.c.event_type == event_type)
        where = and_(*filters)
        with self._sessions() as session:
            total = session.scalar(
                select(func.count()).select_from(medical_events).where(where)
            ) or 0
            rows = session.execute(
                select(medical_events)
                .where(where)
                .order_by(medical_events.c.event_date.desc(), medical_events.c.created_at.desc())
                .limit(limit)
                .offset(offset)
            ).mappings().all()
        return [dict(row) for row in rows], int(total)

    def create_medical_event(self, *, owner_id: str, values: dict[str, Any]) -> dict | None:
        owner = _as_uuid(owner_id)
        if owner is None:
            return None
        with self._sessions() as session, session.begin():
            active_user = session.scalar(
                select(users.c.id).where(
                    users.c.id == owner, users.c.is_active.is_(True),
                )
            )
            if active_user is None:
                return None
            row = session.execute(
                insert(medical_events)
                .values(id=uuid4(), user_id=owner, **values)
                .returning(medical_events)
            ).mappings().one()
            return dict(row)

    def update_medical_event(
        self, *, owner_id: str, event_id: UUID, updates: dict[str, Any],
    ) -> dict | None:
        owner = _as_uuid(owner_id)
        if owner is None:
            return None
        with self._sessions() as session, session.begin():
            predicate = and_(medical_events.c.id == event_id, medical_events.c.user_id == owner)
            if updates:
                updates["updated_at"] = datetime.now(timezone.utc)
                row = session.execute(
                    update(medical_events).where(predicate).values(**updates)
                    .returning(medical_events)
                ).mappings().one_or_none()
            else:
                row = session.execute(
                    select(medical_events).where(predicate)
                ).mappings().one_or_none()
            return dict(row) if row else None

    def delete_medical_event(self, *, owner_id: str, event_id: UUID) -> bool:
        owner = _as_uuid(owner_id)
        if owner is None:
            return False
        with self._sessions() as session, session.begin():
            result = session.execute(
                delete(medical_events).where(
                    medical_events.c.id == event_id,
                    medical_events.c.user_id == owner,
                )
            )
            return result.rowcount == 1
