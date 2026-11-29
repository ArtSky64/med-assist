import re
import time
from pathlib import Path

import psycopg
from psycopg.conninfo import make_conninfo

from medassist.config import get_settings

DATABASE_DIR = Path(__file__).resolve().parents[1] / "infrastructure" / "database-local" / "database"


def _strip_transaction(sql: str) -> str:
    sql = re.sub(r"(?im)^\s*BEGIN;\s*$", "", sql, count=1)
    return re.sub(r"(?im)^\s*COMMIT;\s*$", "", sql, count=1)


def _read(name: str) -> str:
    return _strip_transaction((DATABASE_DIR / name).read_text(encoding="utf-8"))


def main() -> None:
    settings = get_settings()
    dsn = make_conninfo(
        host=settings.postgres_host,
        port=settings.postgres_port,
        dbname=settings.postgres_db,
        user=settings.postgres_user,
        password=settings.postgres_password.get_secret_value(),
    )

    connection = None
    for attempt in range(30):
        try:
            connection = psycopg.connect(dsn)
            break
        except psycopg.OperationalError:
            if attempt == 29:
                raise
            time.sleep(1)

    assert connection is not None
    with connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT to_regclass('public.users') IS NOT NULL, "
                "to_regclass('public.documents') IS NOT NULL"
            )
            users_exists, documents_exists = cursor.fetchone()
            if users_exists != documents_exists:
                raise RuntimeError("Partial database schema detected; resolve it before continuing")
            if not users_exists:
                print("Applying database schema")
                cursor.execute(_read("01_schema.sql"))
            else:
                print("Database schema already present; skipping create")
            print("Applying schema patches")
            cursor.execute(_read("03_deficiency_rules.sql"))
            cursor.execute(_read("04_indicator_history.sql"))
            cursor.execute(_read("05_search_embeddings.sql"))
            print("Applying idempotent seed")
            cursor.execute(_read("02_seed.sql"))
    connection.close()
    print("Database is ready")


if __name__ == "__main__":
    main()
