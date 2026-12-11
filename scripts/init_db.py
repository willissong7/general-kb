#!/usr/bin/env python3
"""Zero-dependency SQLite database initializer for General-KB.

Executes standalone DDL (sql/ddl/*.sql) and DML (sql/dml/*.sql) scripts using
Python's built-in sqlite3 module — no third-party packages required.

For app_config.db:
  1. Seeds all read-only preset templates into `app_config_presets` from sql/dml/02_app_config_seed.sql.
  2. Copies the selected preset verbatim into `app_config_state` (id=1) & `app_config_history` (v1)
     only when `app_config_state` is empty (idempotent).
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
VALID_PRESETS = ("general", "parenting", "tech_docs")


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
    if preset_key not in VALID_PRESETS:
        raise ValueError(f"Unsupported preset '{preset}'. Choose from: {list(VALID_PRESETS)}")

    auth_db = data_dir / "server" / "auth.db"
    config_db = data_dir / "server" / "app_config.db"
    agent_db = data_dir / "agent" / "agent_chat.db"

    # 1. auth.db: DDL + DML
    _exec_sql_file(auth_db, SQL_DIR / "ddl" / "01_auth.sql")
    _exec_sql_file(auth_db, SQL_DIR / "dml" / "01_auth_seed.sql")
    print(f"[ OK ] auth.db 初始化完成 -> {auth_db}")

    # 2. app_config.db: DDL + unified preset seeds -> copy chosen preset into active state if empty
    _exec_sql_file(config_db, SQL_DIR / "ddl" / "02_app_config.sql")
    _exec_sql_file(config_db, SQL_DIR / "dml" / "02_app_config_seed.sql")
    conn = sqlite3.connect(str(config_db))
    try:
        conn.execute(
            """
            INSERT OR IGNORE INTO app_config_state (id, version, config_json, jieba_dict_text, updated_by, updated_at)
            SELECT 1, 1, config_json, jieba_dict_text, ?, strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
            FROM app_config_presets WHERE id = ?
            """,
            (f"preset_{preset_key}", preset_key),
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO app_config_history (version, config_json, jieba_dict_text, change_summary, updated_by, created_at)
            SELECT 1, config_json, jieba_dict_text, ?, ?, strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
            FROM app_config_presets WHERE id = ?
            """,
            (f"首次安装从内置预设 ({preset_key}) 复制初始化配置", f"preset_{preset_key}", preset_key),
        )
        conn.commit()
    finally:
        conn.close()
    print(f"[ OK ] app_config.db 初始化完成 (preset={preset_key}) -> {config_db}")

    # 3. agent_chat.db: DDL
    _exec_sql_file(agent_db, SQL_DIR / "ddl" / "03_agent_chat.sql")
    print(f"[ OK ] agent_chat.db 初始化完成 -> {agent_db}")


def main() -> int:
    parser = argparse.ArgumentParser(description="执行 sql/ddl 与 sql/dml 初始化 General-KB 全部 SQLite 数据库")
    parser.add_argument(
        "--preset",
        choices=list(VALID_PRESETS),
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
