import sqlite3
from pathlib import Path

from werkzeug.security import generate_password_hash

import config


def _py_lower(value):
    """Unicode-aware LOWER() helper for Cyrillic case-insensitive SQLite search."""
    if value is None:
        return None
    return str(value).lower()


def get_connection(db_path=None):
    target = Path(db_path) if db_path is not None else config.DB_PATH
    conn = sqlite3.connect(str(target))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.create_function("py_lower", 1, _py_lower)
    return conn


def init_schema(conn):
    schema_sql = (config.MIGRATIONS_DIR / "001_create_schema.sql").read_text(encoding="utf-8")
    seed_sql = (config.MIGRATIONS_DIR / "002_seed_reference_data.sql").read_text(encoding="utf-8")
    conn.executescript(schema_sql)
    conn.executescript(seed_sql)
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.commit()


def seed_default_users(conn):
    """Create demo accounts for admin, manager and client roles idempotently."""
    defaults = [
        ("admin", "admin123", "Администратор Системы", "admin", "+7-495-100-0001"),
        ("manager", "manager123", "Смирнов Алексей", "manager", "+7-495-100-0002"),
        ("client", "client123", "Волков Дмитрий", "client", "+7-903-100-0003"),
    ]
    for username, password, full_name, role_code, phone in defaults:
        role_row = conn.execute(
            "SELECT id FROM roles WHERE code = ?", (role_code,)
        ).fetchone()
        if not role_row:
            continue
        existing = conn.execute(
            "SELECT id FROM users WHERE username = ?", (username,)
        ).fetchone()
        if existing:
            user_id = existing["id"]
        else:
            cur = conn.execute(
                "INSERT INTO users (username, password_hash, full_name, role_id) VALUES (?, ?, ?, ?)",
                (username, generate_password_hash(password), full_name, role_row["id"]),
            )
            user_id = cur.lastrowid
        conn.execute(
            "INSERT OR IGNORE INTO user_phones (user_id, phone, is_primary) VALUES (?, ?, 1)",
            (user_id, phone),
        )
    conn.commit()


def get_table_names(conn):
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    return [row["name"] for row in rows]


def check_db_connection(db_path=None):
    target = Path(db_path) if db_path is not None else config.DB_PATH
    conn = get_connection(target)
    try:
        version_row = conn.execute("SELECT sqlite_version() AS version").fetchone()
        fk_row = conn.execute("PRAGMA foreign_keys").fetchone()
        tables = get_table_names(conn)
        table_counts = {}
        for tbl in tables:
            cnt = conn.execute(f"SELECT COUNT(*) AS cnt FROM {tbl}").fetchone()["cnt"]
            table_counts[tbl] = cnt
        return {
            "ok": True,
            "db_path": str(target),
            "sqlite_version": version_row["version"],
            "foreign_keys_enabled": bool(fk_row[0]),
            "table_count": len(tables),
            "tables": tables,
            "table_counts": table_counts,
        }
    finally:
        conn.close()
