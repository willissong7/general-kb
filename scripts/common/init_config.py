#!/usr/bin/env python3
"""First-time configuration initializer for data/server/app_config.db.

Usage:
    python scripts/common/init_config.py [--preset general|parenting|tech_docs] [--db data/server/app_config.db] [--force]

Behavior:
    - Idempotent by default: if app_config.db already contains configuration, keeps it untouched.
    - Pass --force to reset the current configuration to the specified built-in preset
      (recorded as a new history version so it remains rollback-safe).
"""

from __future__ import annotations

import argparse
import asyncio
import os
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from kb_common.config_presets import PRESET_DEFINITIONS, build_preset_config
from kb_common.config_store import ConfigStore


async def _run(preset: str, db_path: Path, force: bool, llm_base_url: str | None, llm_model: str | None) -> int:
    store = ConfigStore(db_path)
    try:
        already_exists = db_path.is_file() and db_path.stat().st_size > 0
        snap = await store.initialize(
            preset_id=preset,
            llm_base_url=llm_base_url,
            llm_model_name=llm_model,
        )
        if already_exists and not force:
            print(
                f"[SKIP] {db_path} 已存在配置 (v{snap.version}, id={snap.config.system.id})，"
                f"保持原样未覆盖。如需重置请加 --force。"
            )
            return 0

        if force and already_exists:
            new_cfg, new_jieba = build_preset_config(preset)
            if llm_base_url:
                new_cfg.llm.base_url = llm_base_url
            if llm_model:
                new_cfg.llm.model_name = llm_model
            snap, _ = await store.save_config(
                new_cfg,
                jieba_dict_text=new_jieba,
                updated_by="init_script",
                change_summary=f"初始化脚本重置为内置预设: {preset}",
            )
            print(f"[ OK ] 已重置 {db_path} 为预设 '{preset}' (v{snap.version}, id={snap.config.system.id})")
            return 0

        print(f"[ OK ] 已初始化 {db_path}（预设: {preset}, v{snap.version}, id={snap.config.system.id}）")
        return 0
    finally:
        await store.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="初始化 General-KB SQLite 配置库 (app_config.db)")
    parser.add_argument(
        "--preset",
        choices=sorted(PRESET_DEFINITIONS.keys()),
        default=os.getenv("INIT_PRESET", "general"),
        help="内置场景预设（默认 general）",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=REPO_ROOT / "data" / "server" / "app_config.db",
        help="目标 app_config.db 路径（默认 data/server/app_config.db）",
    )
    parser.add_argument(
        "--llm-base-url",
        default=os.getenv("LLM_BASE_URL") or None,
        help="覆盖初始公用 LLM API 地址（可选）",
    )
    parser.add_argument(
        "--llm-model",
        default=os.getenv("LLM_MODEL_NAME") or None,
        help="覆盖初始对话模型名（可选）",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="若配置库已存在，强制重置为指定预设（写入新版本，可回滚）",
    )
    args = parser.parse_args()
    return asyncio.run(_run(args.preset, args.db, args.force, args.llm_base_url, args.llm_model))


if __name__ == "__main__":
    raise SystemExit(main())
