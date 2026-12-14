"""Apply the memory and audit schema to a caller-selected PostgreSQL schema."""

from pathlib import Path
import re


_SCHEMA_NAME = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
_MIGRATION = Path(__file__).resolve().parents[2] / "migrations" / "001_memory_audit.sql"


def quote_schema(schema: str) -> str:
    if not _SCHEMA_NAME.fullmatch(schema):
        raise ValueError("Invalid database schema name.")
    return f'"{schema}"'


def apply_memory_schema(connection, schema: str) -> None:
    quoted = quote_schema(schema)
    cursor = connection.cursor()
    try:
        cursor.execute(f"CREATE SCHEMA IF NOT EXISTS {quoted}")
        cursor.execute(f"SET search_path TO {quoted}, public")
        for statement in _MIGRATION.read_text(encoding="utf-8").split("\n\n"):
            statement = statement.strip()
            if statement:
                if statement.startswith("CREATE EXTENSION"):
                    cursor.execute("SET search_path TO public")
                    cursor.execute(statement)
                    cursor.execute(f"SET search_path TO {quoted}, public")
                    continue
                cursor.execute(statement)
        connection.commit()
    finally:
        cursor.close()
