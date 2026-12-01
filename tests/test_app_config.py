"""Unit tests for Stage 1 component-isolated YAML config loaders, overrides, and regex validation."""

from pathlib import Path
import pytest

from kb_common.app_config import (
    DEFAULT_EMBED_QUERY_INSTRUCTION,
    load_agent_config,
    load_server_config,
    load_system_config,
)
from kb_common.config import Settings


def test_missing_yaml_falls_back_to_generic_defaults(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    for key in (
        "AUTH_DB_PATH",
        "RAW_DOCS_DIR",
        "JIEBA_DICT_PATH",
        "PEDIATRIC_DICT_PATH",
        "QDRANT_URL",
        "QDRANT_API_KEY",
        "QDRANT_ALIAS",
        "QDRANT_INITIAL_COLLECTION",
        "INFINITY_URL",
        "QUERY_INSTRUCTION",
        "AGENT_DB_PATH",
        "LLM_BASE_URL",
        "MCP_SERVER_URL",
    ):
        monkeypatch.delenv(key, raising=False)

    sys_cfg = load_system_config(config_dir=tmp_path)
    srv_cfg = load_server_config(config_dir=tmp_path, load_dotenv_file=False)
    agt_cfg = load_agent_config(config_dir=tmp_path, load_dotenv_file=False)

    assert sys_cfg.id == "general"
    assert sys_cfg.name == "本地智能知识库助手"
    assert srv_cfg.qdrant.alias == "kb_active"
    assert srv_cfg.qdrant.api_key is None
    assert srv_cfg.mcp.search_tool_name == "search_kb"
    assert srv_cfg.embed_query_instruction == DEFAULT_EMBED_QUERY_INSTRUCTION
    assert agt_cfg.profile_schema.enabled is False
    assert agt_cfg.guardrails.red_flag_rules == []
    assert len(agt_cfg.intent.compiled_chitchat_patterns) >= 1


def test_yaml_loading_and_env_override_priority(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    (tmp_path / "system.yaml").write_text(
        'id: "cooking"\nname: "私房菜谱助手"\nsubtitle: "家庭料理知识库"\ndisclaimer: "注意用火安全。"\n',
        encoding="utf-8",
    )
    (tmp_path / "kb_server.yaml").write_text(
        """
qdrant:
  url: "http://yaml-qdrant:6333"
  api_key: "yaml-key"
  alias: "cooking_kb"
  initial_collection: "cooking_kb_v1"
mcp:
  server_name: "cooking-kb"
  search_tool_name: "search_cooking_kb"
taxonomy:
  default_category: "综合菜谱"
  categories:
    - name: "热菜"
      keywords: ["炒", "焖"]
  custom_taggers:
    - field: "cuisine"
      default_value: "家常"
      patterns:
        "川菜": "(麻婆豆腐|宫保鸡丁|水煮)"
""",
        encoding="utf-8",
    )
    (tmp_path / "kb_agent.yaml").write_text(
        """
upstream:
  llm_base_url: "http://yaml-llm:8080/v1"
  mcp_server_url: "http://yaml-kb:8000/mcp/sse"
profile_schema:
  enabled: true
  title: "厨房偏好"
  stale_days: 0
  fields:
    - key: "spice"
      label: "辣度偏好"
      type: "select"
      options: ["不辣", "微辣", "重辣"]
""",
        encoding="utf-8",
    )

    dotenv_file = tmp_path / ".env"
    dotenv_file.write_text(
        "QDRANT_API_KEY=dotenv-secret\nQDRANT_ALIAS=dotenv_alias\nLLM_BASE_URL=http://dotenv-llm:8080/v1\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("QDRANT_ALIAS", "os_env_alias")
    monkeypatch.delenv("QDRANT_API_KEY", raising=False)
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("MCP_SERVER_URL", raising=False)
    monkeypatch.delenv("QDRANT_URL", raising=False)

    sys_cfg = load_system_config(config_dir=tmp_path)
    srv_cfg = load_server_config(config_dir=tmp_path, load_dotenv_file=True, dotenv_path=dotenv_file)
    agt_cfg = load_agent_config(config_dir=tmp_path, load_dotenv_file=True, dotenv_path=dotenv_file)

    assert sys_cfg.id == "cooking"
    assert sys_cfg.name == "私房菜谱助手"
    # os.environ > .env > YAML
    assert srv_cfg.qdrant.alias == "os_env_alias"
    assert srv_cfg.qdrant.api_key == "dotenv-secret"
    assert srv_cfg.qdrant.url == "http://yaml-qdrant:6333"
    assert srv_cfg.mcp.search_tool_name == "search_cooking_kb"
    assert srv_cfg.taxonomy.all_category_names() == ["热菜", "综合菜谱"]
    assert srv_cfg.taxonomy.tagger_default_map() == {"cuisine": "家常"}

    assert agt_cfg.upstream.llm_base_url == "http://dotenv-llm:8080/v1"
    assert agt_cfg.upstream.mcp_server_url == "http://yaml-kb:8000/mcp/sse"
    assert agt_cfg.profile_schema.enabled is True
    assert agt_cfg.profile_schema.fields[0].key == "spice"

    st = Settings.from_server_config(srv_cfg)
    assert st.qdrant_api_key == "dotenv-secret"
    assert st.qdrant_alias == "os_env_alias"


def test_invalid_regex_raises_on_startup(tmp_path: Path):
    (tmp_path / "kb_agent.yaml").write_text(
        """
guardrails:
  red_flag_rules:
    - label: "broken"
      pattern: "[unclosed_group"
      alert_title: "t"
      alert_message: "m"
""",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="正则表达式非法"):
        load_agent_config(config_dir=tmp_path, load_dotenv_file=False)

    (tmp_path / "kb_server.yaml").write_text(
        """
taxonomy:
  custom_taggers:
    - field: "tag"
      patterns:
        "bad": "(unclosed"
""",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="正则表达式非法"):
        load_server_config(config_dir=tmp_path, load_dotenv_file=False)


def test_yaml_null_lists_and_sections_degrade_cleanly(tmp_path: Path):
    (tmp_path / "kb_server.yaml").write_text(
        """
taxonomy:
  categories:
  custom_taggers:
admin_ui:
""",
        encoding="utf-8",
    )
    (tmp_path / "kb_agent.yaml").write_text(
        """
profile_schema:
  enabled: true
  fields:
intent:
  chitchat_patterns:
guardrails:
  red_flag_rules:
  output_warning_rules:
chat_ui:
  preset_cards:
""",
        encoding="utf-8",
    )
    srv = load_server_config(config_dir=tmp_path, load_dotenv_file=False)
    agt = load_agent_config(config_dir=tmp_path, load_dotenv_file=False)
    assert srv.taxonomy.categories == []
    assert srv.taxonomy.custom_taggers == []
    assert agt.profile_schema.fields == []
    assert agt.intent.chitchat_patterns == []
    assert agt.guardrails.red_flag_rules == []
    assert agt.guardrails.output_warning_rules == []
    assert agt.chat_ui.preset_cards == []
