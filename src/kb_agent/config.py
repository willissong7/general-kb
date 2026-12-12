"""Configuration for kb-agent service integrating AgentConfig YAML and .env overrides."""

from functools import lru_cache
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

from kb_common.app_config import AgentConfig, get_agent_config


class AgentSettings(BaseSettings):
    """Runtime settings for the LangGraph agent."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    llm_base_url: str = "http://localhost:8081/v1"
    llm_model_name: str = "Qwen3-8B-Q4_K_M"
    llm_api_key: str = ""
    mcp_server_url: str = "http://localhost:8088/mcp/sse"
    agent_db_path: Path = Path("/app/data/agent_chat.db")
    request_timeout: float = 120.0

    @classmethod
    def from_agent_config(cls, agent_cfg: AgentConfig) -> "AgentSettings":
        """Build AgentSettings merged with AgentConfig (env/.env > YAML > defaults)."""
        env_settings = cls()
        env_fields = env_settings.model_fields_set
        return cls(
            llm_base_url=(
                env_settings.llm_base_url
                if "llm_base_url" in env_fields
                else agent_cfg.upstream.llm_base_url
            ),
            mcp_server_url=(
                env_settings.mcp_server_url
                if "mcp_server_url" in env_fields
                else agent_cfg.upstream.mcp_server_url
            ),
            agent_db_path=(
                env_settings.agent_db_path
                if "agent_db_path" in env_fields
                else Path(agent_cfg.storage.agent_db_path)
            ),
        )


@lru_cache
def get_agent_settings() -> AgentSettings:
    """Return cached agent settings merged with AgentConfig."""
    return AgentSettings.from_agent_config(get_agent_config())
