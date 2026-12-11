#!/usr/bin/env python3
"""Zero-dependency SQLite database initializer for General-KB.

Executes standalone DDL (sql/ddl/*.sql) and DML (sql/dml/*.sql) scripts using
Python's built-in sqlite3 module — no third-party packages required.

Usage:
    python scripts/init_db.py [--preset general|parenting|tech_docs] [--data-dir data]
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import sqlite3
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

REPO_ROOT = Path(__file__).resolve().parents[1]
SQL_DIR = REPO_ROOT / "sql"

PRESET_SEED_FILES = {
    "general": "02_app_config_seed.sql",
    "parenting": "02_app_config_seed_parenting.sql",
    "tech_docs": "02_app_config_seed_tech_docs.sql",
}


def _exec_sql_file(db_path: Path, sql_file: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    sql_text = sql_file.read_text(encoding="utf-8")
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(sql_text)
        conn.commit()
    finally:
        conn.close()


def init_all_databases(data_dir: Path, preset: str) -> None:
    preset_key = preset.strip().lower()
    if preset_key not in PRESET_SEED_FILES:
        raise ValueError(f"Unsupported preset '{preset}'. Choose from: {sorted(PRESET_SEED_FILES)}")

    auth_db = data_dir / "server" / "auth.db"
    config_db = data_dir / "server" / "app_config.db"
    agent_db = data_dir / "agent" / "agent_chat.db"

    # 1. auth.db: DDL + DML
    _exec_sql_file(auth_db, SQL_DIR / "ddl" / "01_auth.sql")
    _exec_sql_file(auth_db, SQL_DIR / "dml" / "01_auth_seed.sql")
    print(f"[ OK ] auth.db 初始化完成 -> {auth_db}")

    # 2. app_config.db: DDL + DML (selected preset)
    _exec_sql_file(config_db, SQL_DIR / "ddl" / "02_app_config.sql")
    _exec_sql_file(config_db, SQL_DIR / "dml" / PRESET_SEED_FILES[preset_key])
    print(f"[ OK ] app_config.db 初始化完成 (preset={preset_key}) -> {config_db}")

    # 3. agent_chat.db: DDL
    _exec_sql_file(agent_db, SQL_DIR / "ddl" / "03_agent_chat.sql")
    print(f"[ OK ] agent_chat.db 初始化完成 -> {agent_db}")


def main() -> int:
    parser = argparse.ArgumentParser(description="执行 sql/ddl 与 sql/dml 初始化 General-KB 全部 SQLite 数据库")
    parser.add_argument(
        "--preset",
        choices=sorted(PRESET_SEED_FILES.keys()),
        default=os.getenv("INIT_PRESET", "general"),
        help="业务配置初始预设（默认读取 INIT_PRESET 或 general）",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=REPO_ROOT / "data",
        help="数据根目录（默认 data/）",
    )
    args = parser.parse_args()
    init_all_databases(args.data_dir, args.preset)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
