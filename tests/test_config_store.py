"""Unit tests for UnifiedDynamicConfig, ConfigStore, built-in preset init, and rollback."""

from __future__ import annotations

from pathlib import Path
import pytest
from pydantic import ValidationError

from kb_common.app_config import UnifiedDynamicConfig, mask_secret
from kb_server.config_store import ConfigStore


@pytest.mark.asyncio
async def test_initialize_from_builtin_preset(tmp_path: Path):
    store = ConfigStore(tmp_path / "app_config.db")
    snap = await store.initialize(preset_id="parenting", llm_base_url="http://10.0.0.5:8081/v1")
    try:
        assert snap.version == 1
        assert snap.config.system.id == "parenting"
        assert snap.config.system.name == "育儿智能助手"
        assert snap.config.llm.base_url == "http://10.0.0.5:8081/v1"
        assert "对乙酰氨基酚" in snap.jieba_dict_text
        # Re-initializing an existing DB is idempotent (must not overwrite)
        snap_again = await store.initialize(preset_id="tech_docs")
        assert snap_again.version == 1
        assert snap_again.config.system.id == "parenting"
    finally:
        await store.close()


@pytest.mark.asyncio
async def test_save_preserves_masked_secret_and_supports_rollback(tmp_path: Path):
    store = ConfigStore(tmp_path / "app_config.db")
    snap1 = await store.initialize(preset_id="general")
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


@pytest.mark.asyncio
async def test_invalid_regex_rejected_and_presets_valid(tmp_path: Path):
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

    store = ConfigStore(tmp_path / "presets.db")
    await store.initialize(preset_id="general")
    try:
        presets = await store.list_presets()
        assert {p["id"] for p in presets} == {"general", "parenting", "tech_docs"}
        for p in presets:
            cfg, _ = await store.get_preset(p["id"])
            assert cfg.system.name
    finally:
        await store.close()
