"""Loader for standalone SQLite DDL & DML scripts under sql/."""

from __future__ import annotations

import os
from pathlib import Path


def resolve_sql_dir() -> Path:
    """Locate the standalone sql/ directory (env -> /app/sql -> repo root sql/)."""
    env_dir = os.getenv("KB_SQL_DIR", "").strip()
    if env_dir:
        p = Path(env_dir)
        if p.is_dir():
            return p

    candidates = [
        Path("/app/sql"),
        Path(__file__).resolve().parents[2] / "sql",
        Path.cwd() / "sql",
    ]
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    raise FileNotFoundError(
        f"Cannot locate standalone sql/ directory (searched: {[str(c) for c in candidates]})"
    )


def load_sql(relative_path: str) -> str:
    """Read a UTF-8 SQL file relative to sql/ (e.g. 'ddl/01_auth.sql')."""
    sql_path = resolve_sql_dir() / relative_path
    if not sql_path.is_file():
        raise FileNotFoundError(f"SQL script not found: {sql_path}")
    return sql_path.read_text(encoding="utf-8")
