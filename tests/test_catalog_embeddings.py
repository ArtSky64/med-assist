from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from medassist import catalog_embeddings
from medassist.config import Settings
from medassist.deficiency_rules import REFERENCE_RULES


@pytest.fixture
def settings():
    return Settings(
        _env_file=None,
        embeddings_url="https://embeddings.example.test/v1/embeddings",
        embeddings_model="test-model",
    )


def test_unconfigured_refresh_does_not_need_database_or_api(monkeypatch):
    sessions = MagicMock()
    embed = MagicMock(side_effect=AssertionError("Unexpected request"))
    monkeypatch.setattr(catalog_embeddings, "embed_text", embed)
    summary = catalog_embeddings.refresh_embeddings(
        sessions, Settings(_env_file=None, embeddings_url=None, embeddings_model=""),
    )
    assert summary.configured is False
    sessions.begin.assert_not_called()
    embed.assert_not_called()


def test_refresh_commits_invalidation_and_handles_partial_failure(settings, monkeypatch):
    sessions = MagicMock()
    transaction = sessions.begin.return_value
    session = transaction.__enter__.return_value
    indicator_id, rule_id, changed_id = uuid4(), uuid4(), uuid4()
    indicator_rows = [
        {"id": indicator_id, "source_text": "Справочный показатель", "fingerprint": "indicator"},
    ]
    rule_rows = [
        {"id": rule_id, "source_text": "Справочное правило", "fingerprint": "rule"},
        {"id": changed_id, "source_text": "Обновлённое правило", "fingerprint": "changed"},
    ]
    writes = {}

    def execute(statement, params):
        sql = str(statement)
        response = MagicMock()
        if sql.lstrip().startswith("SELECT"):
            rows = indicator_rows if "public.indicator_dict" in sql else rule_rows
            response.mappings.return_value.all.return_value = rows
        elif "CAST(:embedding AS vector)" in sql:
            assert "AND " in sql and "= :fingerprint" in sql
            writes[params["id"]] = params
            response.rowcount = int(params["id"] != changed_id)
        else:
            assert "SET embedding = NULL, embedding_fingerprint = NULL" in sql
        assert "doctor_question" not in sql
        return response

    session.execute.side_effect = execute

    def embed(source, _settings):
        assert transaction.__enter__.call_count == transaction.__exit__.call_count
        if source == "Справочное правило":
            return None
        return [1.0] * 1024

    monkeypatch.setattr(catalog_embeddings, "embed_text", embed)
    summary = catalog_embeddings.refresh_embeddings(sessions, settings)
    assert summary == catalog_embeddings.RefreshResult(
        indexed=1, unavailable=1, changed_during_refresh=1,
    )
    assert set(writes) == {indicator_id, changed_id}
    assert writes[indicator_id]["fingerprint"] == "indicator"


def test_cli_applies_and_commits_seed_before_refresh(settings, monkeypatch, tmp_path):
    seed = tmp_path / "seed.sql"
    seed.write_text("SELECT 'Справочник';", encoding="utf-8")
    sessions = MagicMock()
    transaction = sessions.begin.return_value
    session = transaction.__enter__.return_value
    monkeypatch.setattr("sys.argv", ["catalog_embeddings", "--catalog-sql", str(seed)])
    monkeypatch.setattr(catalog_embeddings, "get_settings", lambda: settings)
    monkeypatch.setattr(catalog_embeddings, "make_session_factory", lambda _: sessions)

    def refresh(factory, config):
        assert factory is sessions and config is settings
        session.connection().exec_driver_sql.assert_called_once_with(
            "SELECT 'Справочник';", execution_options={"no_parameters": True},
        )
        transaction.__exit__.assert_called_once_with(None, None, None)
        return catalog_embeddings.RefreshResult(unavailable=1)

    monkeypatch.setattr(catalog_embeddings, "refresh_embeddings", refresh)
    catalog_embeddings.main()


def test_reference_rules_seed_uses_runtime_ids_and_no_fixed_threshold():
    sessions = MagicMock()
    session = sessions.begin.return_value.__enter__.return_value
    catalog_embeddings.seed_reference_rules(sessions)
    statement, rules = session.execute.call_args.args
    assert "ON CONFLICT (id) DO UPDATE" in str(statement)
    assert "threshold_source" in str(statement)
    assert rules == list(REFERENCE_RULES.values())
    assert all(rule["threshold_source"] == "ref_min" for rule in rules)
