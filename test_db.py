"""Check PostgreSQL connectivity without printing connection details."""
import psycopg

from database import get_connection


def main():
    try:
        with get_connection() as conn:
            conn.execute("SET TRANSACTION READ ONLY")
            conn.execute("SELECT 1").fetchone()
    except (psycopg.Error, RuntimeError):
        print("Database connection failed. Check DATABASE_URL and network access.")
        return 1
    print("PostgreSQL connection verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
