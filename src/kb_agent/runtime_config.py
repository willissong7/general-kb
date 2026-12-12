"""Remote hot-reloadable config cache for kb-agent synchronized from kb-server."""

from __future__ import annotations

import logging
import time
from typing import Optional

import httpx

from kb_agent.config import AgentSettings
from kb_common.app_config import (
    DEFAULT_SYSTEM_ICON_DATA_URL,
    AgentConfig,
    LlmRuntimeConfig,
    SystemConfig,
    UnifiedDynamicConfig,
    WebSearchConfig,
    get_agent_config,
    get_system_config,
)

logger = logging.getLogger("kb_agent.runtime_config")


class RemoteConfigManager:
    """Pulls and caches UnifiedDynamicConfig from kb-server with 5s debounce and graceful fallback."""

    def __init__(
        self,
        *,
        kb_server_root: str,
        base_settings: AgentSettings,
        ttl_seconds: float = 5.0,
    ) -> None:
        self.kb_server_root = kb_server_root.rstrip("/")
        self.base_settings = base_settings
        self.ttl_seconds = ttl_seconds
        self._version: int = 0
        self._last_checked: float = 0.0
        self._site_icon: str = DEFAULT_SYSTEM_ICON_DATA_URL
        self._base_agent_cfg: AgentConfig = get_agent_config()
        self._config: UnifiedDynamicConfig = UnifiedDynamicConfig(
            system=get_system_config(),
            llm=LlmRuntimeConfig(
                base_url=base_settings.llm_base_url,
                model_name=base_settings.llm_model_name,
                api_key=base_settings.llm_api_key,
                request_timeout=base_settings.request_timeout,
            ),
            profile_schema=self._base_agent_cfg.profile_schema,
            prompts=self._base_agent_cfg.prompts,
            intent=self._base_agent_cfg.intent,
            guardrails=self._base_agent_cfg.guardrails,
            chat_ui=self._base_agent_cfg.chat_ui,
        )

    @property
    def version(self) -> int:
        return self._version

    @property
    def site_icon(self) -> str:
        return self._site_icon

    async def refresh(self, *, force: bool = False) -> UnifiedDynamicConfig:
        """Refresh config from kb-server if TTL expired or forced; never raises."""
        now = time.monotonic()
        if not force and (now - self._last_checked) < self.ttl_seconds:
            return self._config
        self._last_checked = now

        params = {"since_version": self._version} if (self._version > 0 and not force) else {}
        url = f"{self.kb_server_root}/api/config/runtime"
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                resp = await client.get(url, params=params)
                if resp.status_code != 200:
                    return self._config
                data = resp.json()
            if data.get("site_icon"):
                self._site_icon = str(data["site_icon"])
            if data.get("changed") and isinstance(data.get("config"), dict):
                self._config = UnifiedDynamicConfig.model_validate(data["config"])
                self._version = int(data.get("version", self._version))
                logger.info("Synced runtime config v%d from kb-server", self._version)
        except Exception as exc:
            logger.debug("Runtime config sync skipped (%s); keeping v%d", exc, self._version)
        return self._config

    def current_unified(self) -> UnifiedDynamicConfig:
        return self._config

    def current_system(self) -> SystemConfig:
        return self._config.system

    def current_agent(self) -> AgentConfig:
        return self._config.to_agent_config(self._base_agent_cfg)

    def current_web_search(self) -> WebSearchConfig:
        return self._config.web_search

    def current_settings(self) -> AgentSettings:
        """Return AgentSettings reflecting hot-reloaded LLM base_url/model/api_key/timeout."""
        return AgentSettings(
            llm_base_url=self._config.llm.base_url or self.base_settings.llm_base_url,
            llm_model_name=self._config.llm.model_name or self.base_settings.llm_model_name,
            llm_api_key=self._config.llm.api_key or self.base_settings.llm_api_key,
            mcp_server_url=self.base_settings.mcp_server_url,
            agent_db_path=self.base_settings.agent_db_path,
            request_timeout=self._config.llm.request_timeout or self.base_settings.request_timeout,
        )
