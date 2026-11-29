from datetime import date, datetime, timezone
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from medassist import main
from medassist.auth import create_authenticate
from medassist.config import Settings
from medassist.identity_repository import DuplicateEmailError
from tests.doubles import MemoryDocuments, MemoryStorage

SECRET = "test-only-secret-at-least-32-bytes-long"


class MemoryIdentity:
    def __init__(self):
        self.users: dict[UUID, dict] = {}
        self.by_email: dict[str, dict] = {}
        self.profiles: dict[UUID, dict] = {}
        self.events: list[dict] = []

    def ping(self):
        return None

    def create_user(self, *, email, password_hash, consent_given_at):
        if email in self.by_email:
            raise DuplicateEmailError
        user_id = uuid4()
        now = datetime.now(timezone.utc)
        user = {
            "id": user_id,
            "email": email,
            "password_hash": password_hash,
            "full_name": None,
            "phone": None,
            "date_of_birth": None,
            "sex": None,
            "is_active": True,
            "consent_given_at": consent_given_at,
            "created_at": now,
            "updated_at": None,
        }
        self.users[user_id] = user
        self.by_email[email] = user
        self.profiles[user_id] = {
            "id": uuid4(),
            "user_id": user_id,
            "email": email,
            "full_name": None,
            "phone": None,
            "date_of_birth": None,
            "sex": None,
            "blood_type": None,
            "allergies": [],
            "chronic_conditions": [],
            "notes": None,
        }
        return dict(user)

    def get_user_by_email(self, email):
        user = self.by_email.get(email)
        return dict(user) if user else None

    def get_user_by_id(self, user_id):
        user = self.users.get(UUID(str(user_id)))
        return dict(user) if user else None

    def get_profile(self, *, owner_id):
        profile = self.profiles.get(UUID(str(owner_id)))
        return dict(profile) if profile else None

    def update_profile(self, *, owner_id, updates):
        owner = UUID(str(owner_id))
        profile = self.profiles.get(owner)
        if profile is None:
            return None
        user_fields = {"full_name", "phone", "date_of_birth", "sex"}
        for key, value in updates.items():
            if key in user_fields:
                self.users[owner][key] = value
                profile[key] = value
            elif key == "allergies" and value is None:
                profile[key] = []
            elif key == "chronic_conditions" and value is None:
                profile[key] = []
            else:
                profile[key] = value
        return dict(profile)

    def list_medical_events(self, *, owner_id, limit, offset, event_type=None):
        owner = UUID(str(owner_id))
        rows = [
            dict(event) for event in self.events
            if event["user_id"] == owner
            and (event_type is None or event["event_type"] == event_type)
        ]
        rows.sort(key=lambda item: (item["event_date"], item["created_at"]), reverse=True)
        return rows[offset:offset + limit], len(rows)

    def create_medical_event(self, *, owner_id, values):
        owner = UUID(str(owner_id))
        if owner not in self.users:
            return None
        now = datetime.now(timezone.utc)
        event = {
            "id": uuid4(),
            "user_id": owner,
            "event_type": values["event_type"],
            "title": values["title"],
            "event_date": values["event_date"],
            "description": values.get("description"),
            "facility_name": values.get("facility_name"),
            "doctor_name": values.get("doctor_name"),
            "is_significant": values.get("is_significant", False),
            "created_at": now,
            "updated_at": None,
        }
        self.events.append(event)
        return dict(event)

    def update_medical_event(self, *, owner_id, event_id, updates):
        for event in self.events:
            if event["id"] == event_id and event["user_id"] == UUID(str(owner_id)):
                event.update(updates)
                return dict(event)
        return None

    def delete_medical_event(self, *, owner_id, event_id):
        remaining = [
            event for event in self.events
            if not (event["id"] == event_id and event["user_id"] == UUID(str(owner_id)))
        ]
        if len(remaining) == len(self.events):
            return False
        self.events = remaining
        return True


@pytest.fixture
def environment():
    settings = Settings(_env_file=None, jwt_secret=SECRET)
    identity = MemoryIdentity()
    app = main.create_app(
        settings=settings,
        identity_repository=identity,
        authenticate=create_authenticate(identity, settings),
        repository=MemoryDocuments(),
        storage=MemoryStorage(),
    )
    with TestClient(app) as client:
        yield client, identity


def register(client, email):
    return client.post(
        "/auth/register",
        json={"email": email, "password": "long-enough-password", "consent": True},
    )


def login(client, email):
    return client.post(
        "/auth/login", json={"email": email, "password": "long-enough-password"}
    )


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_register_login_and_me(environment):
    client, _ = environment
    created = register(client, "Patient@Example.com")
    assert created.status_code == 201
    assert created.json()["email"] == "patient@example.com"
    assert "password_hash" not in created.json()
    assert register(client, "patient@example.com").status_code == 409

    token = login(client, "PATIENT@example.com").json()["access_token"]
    me = client.get("/me", headers=auth(token))
    assert me.status_code == 200
    assert me.json()["email"] == "patient@example.com"
    assert client.get("/me").status_code == 401


def test_login_rejects_wrong_password_and_missing_consent(environment):
    client, _ = environment
    assert client.post(
        "/auth/register",
        json={"email": "nope@example.com", "password": "long-enough-password", "consent": False},
    ).status_code == 422
    register(client, "patient@example.com")
    assert client.post(
        "/auth/login", json={"email": "patient@example.com", "password": "wrong-password"}
    ).status_code == 401


def test_profile_partial_update(environment):
    client, _ = environment
    register(client, "patient@example.com")
    token = login(client, "patient@example.com").json()["access_token"]
    profile = client.get("/me/profile", headers=auth(token))
    assert profile.status_code == 200
    assert profile.json()["allergies"] == []

    updated = client.put(
        "/me/profile", headers=auth(token),
        json={"sex": "F", "allergies": ["penicillin"], "notes": "observed"},
    )
    assert updated.status_code == 200
    assert updated.json()["sex"] == "F"
    assert updated.json()["allergies"] == ["penicillin"]
    assert client.put(
        "/me/profile", headers=auth(token), json={"sex": "X"}
    ).status_code == 422


def test_medical_events_are_owner_scoped(environment):
    client, _ = environment
    register(client, "first@example.com")
    first_token = login(client, "first@example.com").json()["access_token"]
    created = client.post(
        "/medical-events", headers=auth(first_token),
        json={
            "event_type": "vaccination", "title": "Flu shot",
            "event_date": date(2026, 10, 1).isoformat(), "is_significant": True,
        },
    )
    assert created.status_code == 201
    event_id = created.json()["id"]

    listed = client.get("/medical-events", headers=auth(first_token))
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    filtered = client.get(
        "/medical-events", headers=auth(first_token), params={"event_type": "surgery"}
    )
    assert filtered.json()["total"] == 0

    register(client, "second@example.com")
    second_token = login(client, "second@example.com").json()["access_token"]
    assert client.get("/medical-events", headers=auth(second_token)).json()["total"] == 0
    assert client.put(
        f"/medical-events/{event_id}", headers=auth(second_token), json={"title": "Stolen"}
    ).status_code == 404
    assert client.delete(
        f"/medical-events/{event_id}", headers=auth(second_token)
    ).status_code == 404

    changed = client.put(
        f"/medical-events/{event_id}", headers=auth(first_token), json={"title": "Updated"}
    )
    assert changed.status_code == 200
    assert changed.json()["title"] == "Updated"
    assert client.delete(
        f"/medical-events/{event_id}", headers=auth(first_token)
    ).status_code == 204


def test_health_and_readiness(environment):
    client, _ = environment
    assert client.get("/healthz").json() == {"status": "ok"}
    assert client.get("/readyz").json() == {"status": "ready"}
