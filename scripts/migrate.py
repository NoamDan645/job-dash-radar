from pathlib import Path

from db import connect

MIGRATIONS = Path(__file__).resolve().parent.parent / "db" / "migrations"


def migrate():
    with connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                filename TEXT PRIMARY KEY,
                applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
            """
        )
        done = {row["filename"] for row in conn.execute("SELECT filename FROM schema_migrations")}

        for file in sorted(MIGRATIONS.glob("*.sql")):
            if file.name in done:
                continue
            # each file runs in its own transaction: all of it or nothing
            with conn.transaction():
                conn.execute(file.read_text(encoding="utf-8"))
                conn.execute("INSERT INTO schema_migrations (filename) VALUES (%s)", (file.name,))
            print("Applied", file.name)

    print("Database is up to date")


if __name__ == "__main__":
    migrate()
