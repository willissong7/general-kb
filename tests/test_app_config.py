"""Unit tests for environment-only config loaders, override priority, and regex validation."""

from pathlib import Path
import pytest
from pydantic import ValidationError

from kb_common.app_config import (
    AgentConfig,
    DEFAULT_EMBED_QUERY_INSTRUCTION,
    ServerConfig,
    load_agent_config,
    load_server_config,
    load_system_config,
)


def test_builtin_generic_defaults(monkeypatch: pytest.MonkeyPatch):
    for key in (
        "AUTH_DB_PATH",
        "RAW_DOCS_DIR",
        "JIEBA_DICT_PATH",
        "QDRANT_URL",
        "QDRANT_API_KEY",
        "QDRANT_ALIAS",
        "QDRANT_INITIAL_COLLECTION",
        "INFINITY_URL",
        "QUERY_INSTRUCTION",
        "MCP_SERVER_NAME",
        "MCP_SEARCH_TOOL_NAME",
        "AGENT_DB_PATH",
        "LLM_BASE_URL",
        "MCP_SERVER_URL",
    ):
        monkeypatch.delenv(key, raising=False)

    sys_cfg = load_system_config()
    srv_cfg = load_server_config(load_dotenv_file=False)
    agt_cfg = load_agent_config(load_dotenv_file=False)

    assert sys_cfg.id == "general"
    assert sys_cfg.name == "本地智能知识库助手"
    assert srv_cfg.qdrant.alias == "kb_active"
    assert srv_cfg.qdrant.api_key is None
    assert srv_cfg.mcp.search_tool_name == "search_kb"
    assert srv_cfg.embed_query_instruction == DEFAULT_EMBED_QUERY_INSTRUCTION
    assert agt_cfg.profile_schema.enabled is False
    assert agt_cfg.guardrails.red_flag_rules == []
    assert len(agt_cfg.intent.compiled_chitchat_patterns) >= 1


def test_env_override_priority(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    dotenv_file = tmp_path / ".env"
    dotenv_file.write_text(
        "QDRANT_API_KEY=dotenv-secret\n"
        "QDRANT_ALIAS=dotenv_alias\n"
        "LLM_BASE_URL=http://dotenv-llm:8080/v1\n"
        "MCP_SEARCH_TOOL_NAME=search_custom_kb\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("QDRANT_ALIAS", "os_env_alias")
    monkeypatch.delenv("QDRANT_API_KEY", raising=False)
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("MCP_SEARCH_TOOL_NAME", raising=False)

    srv_cfg = load_server_config(load_dotenv_file=True, dotenv_path=dotenv_file)
    agt_cfg = load_agent_config(load_dotenv_file=True, dotenv_path=dotenv_file)

    # os.environ > .env > built-in defaults
    assert srv_cfg.qdrant.alias == "os_env_alias"
    assert srv_cfg.qdrant.api_key == "dotenv-secret"
    assert srv_cfg.mcp.search_tool_name == "search_custom_kb"
    assert agt_cfg.upstream.llm_base_url == "http://dotenv-llm:8080/v1"


def test_invalid_regex_rejected_in_models():
    with pytest.raises(ValidationError):
        AgentConfig.model_validate(
            {
                "guardrails": {
                    "red_flag_rules": [
                        {"label": "bad", "pattern": "[unclosed", "alert_title": "t", "alert_message": "m"}
                    ]
                }
            }
        )

    with pytest.raises(ValidationError):
        ServerConfig.model_validate(
            {
                "taxonomy": {
                    "custom_taggers": [
                        {"field": "age_stage", "default_value": "通用", "patterns": {"bad": "(unclosed"}}
                    ]
                }
            }
        )
