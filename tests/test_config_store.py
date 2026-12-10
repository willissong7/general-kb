"""Unit tests for Stage 1: UnifiedDynamicConfig, ConfigStore, YAML seeding, and presets."""

from __future__ import annotations

from pathlib import Path
import pytest
from pydantic import ValidationError

from kb_common.app_config import UnifiedDynamicConfig, mask_secret
from kb_common.config_presets import build_preset_config, list_presets
from kb_common.config_store import ConfigStore


@pytest.mark.asyncio
async def test_bootstrap_seeds_from_yaml_and_jieba(tmp_path: Path):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    (cfg_dir / "system.yaml").write_text(
        'id: "demo"\nname: "测试知识库"\nsubtitle: "测试副标题"\n',
        encoding="utf-8",
    )
    (cfg_dir / "kb_agent.yaml").write_text(
        'prompts:\n  role_instruction: "自定义角色"\n',
        encoding="utf-8",
    )
    (cfg_dir / "jieba_dict.txt").write_text("自定义词条 999 n\n", encoding="utf-8")

    store = ConfigStore(tmp_path / "app_config.db")
    snap = await store.initialize(config_dir=cfg_dir, llm_base_url="http://10.0.0.5:8081/v1")
    try:
        assert snap.version == 1
        assert snap.config.system.name == "测试知识库"
        assert snap.config.prompts.role_instruction == "自定义角色"
        assert snap.config.llm.base_url == "http://10.0.0.5:8081/v1"
        assert "自定义词条" in snap.jieba_dict_text
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_save_preserves_masked_secret_and_supports_rollback(tmp_path: Path):
    store = ConfigStore(tmp_path / "app_config.db")
    snap1 = await store.initialize(config_dir=tmp_path / "empty_cfg")
    try:
        # Save real API key
        cfg2 = snap1.config.model_dump(mode="json")
        cfg2["web_search"]["enabled"] = True
        cfg2["web_search"]["provider"] = "tavily"
        cfg2["web_search"]["api_key"] = "tvly-super-secret-9988"
        cfg2["web_search"]["allowed_domains"] = ["https://who.int/news", "AAP.ORG", "who.int"]
        snap2, reindex2 = await store.save_config(cfg2, change_summary="启用联网")
        assert snap2.version == 2
        assert reindex2 is False
        assert snap2.config.web_search.api_key == "tvly-super-secret-9988"
        assert snap2.config.web_search.allowed_domains == ["who.int", "aap.org"]

        # Submit masked API key + taxonomy change -> secret preserved, requires_reindex=True
        cfg3 = snap2.config.masked_dict()
        assert cfg3["web_search"]["api_key"] == mask_secret("tvly-super-secret-9988")
        cfg3["taxonomy"]["default_category"] = "新默认分类"
        snap3, reindex3 = await store.save_config(cfg3, change_summary="改分类")
        assert snap3.version == 3
        assert reindex3 is True
        assert snap3.config.web_search.api_key == "tvly-super-secret-9988"

        # Rollback to v1
        snap4, _ = await store.rollback(1)
        assert snap4.version == 4
        assert snap4.config.web_search.enabled is False
        history = await store.list_history()
        assert len(history) == 4
        assert history[0]["version"] == 4
    finally:
        await store.close()


def test_invalid_regex_rejected_and_presets_valid():
    with pytest.raises(ValidationError):
        UnifiedDynamicConfig.model_validate(
            {
                "guardrails": {
                    "red_flag_rules": [
                        {"label": "bad", "pattern": "[unclosed_regex"}
                    ]
                }
            }
        )

    presets = list_presets()
    assert {p["id"] for p in presets} == {"general", "parenting", "tech_docs"}
    for p in presets:
        cfg, _ = build_preset_config(p["id"])
        assert cfg.system.name
