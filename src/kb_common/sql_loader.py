"""Loader for standalone SQLite DDL & DML scripts under sql/."""

from __future__ import annotations

import os
from pathlib import Path

_PRESET_SEED_MAP = {
    "general": "dml/02_app_config_seed.sql",
    "parenting": "dml/02_app_config_seed_parenting.sql",
    "tech_docs": "dml/02_app_config_seed_tech_docs.sql",
}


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


def config_seed_sql_path(preset_id: str | None) -> str:
    """Map preset_id to its corresponding standalone DML seed file."""
    key = (preset_id or os.getenv("INIT_PRESET", "general")).strip().lower()
    return _PRESET_SEED_MAP.get(key, _PRESET_SEED_MAP["general"])
