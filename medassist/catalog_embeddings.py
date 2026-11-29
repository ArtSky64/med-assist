import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from medassist.catalog_embedding_sql import INDICATOR_INPUT, RULE_INPUT, fingerprint
from medassist.config import Settings, get_settings, make_session_factory
from medassist.deficiency_rules import REFERENCE_RULES
from medassist.embeddings import embed_text, embedding_profile

_CATALOGS = (
    ("public.indicator_dict", "i", INDICATOR_INPUT),
    ("public.deficiency_rules", "r", RULE_INPUT),
)


@dataclass
class RefreshResult:
    indexed: int = 0
    unavailable: int = 0
    changed_during_refresh: int = 0
    configured: bool = True


def seed_reference_rules(sessions: sessionmaker) -> None:
    # Use the same IDs and texts as the built-in rules used by insights and the conspect.
    with sessions.begin() as session:
        session.execute(text("""
            INSERT INTO public.deficiency_rules (
                id, indicator_code, condition_operator, threshold_source, unit,
                possible_deficiency, attention_level, explanation, doctor_question
            ) VALUES (
                :id, :indicator_code, :condition_operator, :threshold_source, :unit,
                :possible_deficiency, :attention_level, :explanation, :doctor_question
            )
            ON CONFLICT (id) DO UPDATE SET
                indicator_code = EXCLUDED.indicator_code,
                condition_operator = EXCLUDED.condition_operator,
                threshold_source = EXCLUDED.threshold_source,
                threshold_value = NULL,
                threshold_max = NULL,
                unit = EXCLUDED.unit,
                possible_deficiency = EXCLUDED.possible_deficiency,
                attention_level = EXCLUDED.attention_level,
                explanation = EXCLUDED.explanation,
                doctor_question = EXCLUDED.doctor_question
        """), list(REFERENCE_RULES.values()))


def refresh_embeddings(sessions: sessionmaker, settings: Settings) -> RefreshResult:
    profile = embedding_profile(settings)
    if profile is None:
        return RefreshResult(configured=False)

    summary = RefreshResult()
    # SQL identifiers and expressions below come only from the fixed catalog definitions.
    for table, alias, source in _CATALOGS:
        current = fingerprint(source)
        missing = f"""(
            {alias}.embedding IS NULL OR {alias}.embedding_fingerprint IS DISTINCT FROM {current}
        )"""
        params = {"embedding_profile": profile}

        with sessions.begin() as session:
            session.execute(text(f"""
                UPDATE {table} AS {alias}
                SET embedding = NULL, embedding_fingerprint = NULL
                WHERE ({alias}.embedding IS NOT NULL OR {alias}.embedding_fingerprint IS NOT NULL)
                  AND (NOT {alias}.is_active OR {missing})
            """), params)
            pending = session.execute(text(f"""
                SELECT {alias}.id, {source} AS source_text, {current} AS fingerprint
                FROM {table} AS {alias}
                WHERE {alias}.is_active AND {missing}
                ORDER BY {alias}.id
            """), params).mappings().all()

        write_embedding = text(f"""
            UPDATE {table} AS {alias}
            SET embedding = CAST(:embedding AS vector), embedding_fingerprint = :fingerprint
            WHERE {alias}.id = :id AND {alias}.is_active
              AND {current} = :fingerprint AND {missing}
        """)
        for entry in pending:
            vector = embed_text(entry["source_text"], settings)
            if vector is None:
                summary.unavailable += 1
                continue
            with sessions.begin() as session:
                updated = session.execute(write_embedding, {
                    **params, "id": entry["id"], "fingerprint": entry["fingerprint"],
                    "embedding": str(vector),
                }).rowcount
            if updated:
                summary.indexed += 1
            else:
                summary.changed_during_refresh += 1
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Apply a catalog seed or update and refresh its search embeddings.",
    )
    parser.add_argument(
        "--catalog-sql",
        metavar="FILE",
        help="Trusted local catalog SQL file, or - to read the file contents from stdin.",
    )
    parser.add_argument(
        "--seed-reference-rules", action="store_true",
        help="Seed the four reference-based rules after the indicator dictionary.",
    )
    args = parser.parse_args()
    settings = get_settings()
    sessions = make_session_factory(settings)

    try:
        if args.catalog_sql:
            sql = (
                sys.stdin.buffer.read().decode("utf-8-sig")
                if args.catalog_sql == "-"
                else Path(args.catalog_sql).read_text(encoding="utf-8-sig")
            )
            with sessions.begin() as session:
                session.connection().exec_driver_sql(sql, execution_options={"no_parameters": True})
            print("Catalog SQL applied.")
        if args.seed_reference_rules:
            seed_reference_rules(sessions)
            print("Reference rules seeded.")

        summary = refresh_embeddings(sessions, settings)
    except (OSError, UnicodeError, SQLAlchemyError):
        parser.exit(
            1, "Could not apply catalog SQL or refresh embeddings. Check the file and database schema.\n",
        )

    if summary.configured:
        print(
            f"Indexed: {summary.indexed}. Embedding unavailable: {summary.unavailable}. "
            f"Skipped after concurrent changes: {summary.changed_during_refresh}."
        )
    else:
        print("Embeddings are disabled. Text search remains available.")


if __name__ == "__main__":
    main()
