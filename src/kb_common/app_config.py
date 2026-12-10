"""Component-isolated YAML configuration models and loaders.

Configuration files under config/ (mounted read-only into containers):
- config/system.yaml     : Shared brand metadata (kb-server & kb-agent)
- config/kb_server.yaml  : Storage, Qdrant, Infinity, MCP, taxonomy, /admin UI (kb-server & kb_ingest)
- config/kb_agent.yaml   : Storage, upstream URLs, profile schema, prompts, intent, guardrails, /chat UI (kb-agent)

Priority: os.environ / .env > config/*.yaml > built-in generic defaults.
Missing YAML files gracefully fall back to built-in generic defaults.
"""

from functools import lru_cache
import os
from pathlib import Path
import re
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, PrivateAttr, field_validator, model_validator
import yaml

DEFAULT_EMBED_QUERY_INSTRUCTION = (
    "Instruct: Given a user question, retrieve relevant passages from the knowledge base.\nQuery: "
)

_DEFAULT_CHITCHAT_PATTERNS = [
    r"^(你好|您好|嗨|hi|hello|在吗|早上好|晚上好|下午好|谢谢|感谢|多谢|再见|拜拜|你是谁|你能做什么|介绍一下你自己)[！!。.~～\s]*$"
]


def resolve_config_dir(config_dir: Optional[Path] = None) -> Path:
    """Resolve the active config/ directory path."""
    if config_dir is not None:
        return Path(config_dir)
    env_dir = os.getenv("KB_CONFIG_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    docker_dir = Path("/app/config")
    if docker_dir.is_dir():
        return docker_dir
    repo_dir = Path(__file__).resolve().parents[2] / "config"
    if repo_dir.is_dir():
        return repo_dir
    return Path("config")


def _parse_dotenv_file(dotenv_path: Path) -> dict[str, str]:
    """Parse key=value pairs from a .env file without mutating os.environ."""
    if not dotenv_path.is_file():
        return {}
    values: dict[str, str] = {}
    for raw_line in dotenv_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and ((val[0] == val[-1] == '"') or (val[0] == val[-1] == "'")):
            val = val[1:-1]
        if key:
            values[key] = val
    return values


def _get_env_value(key: str, dotenv_values: dict[str, str]) -> Optional[str]:
    """Return non-empty env override with priority os.environ > .env."""
    val = os.environ.get(key)
    if val is not None and val.strip() != "":
        return val.strip()
    dval = dotenv_values.get(key)
    if dval is not None and dval.strip() != "":
        return dval.strip()
    return None


def _load_yaml_dict(path: Path) -> dict[str, Any]:
    """Load a YAML mapping from path; return empty dict if missing or empty."""
    if not path.is_file():
        return {}
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"配置文件 {path} 顶层必须是 YAML 映射（key: value）")
    return raw


# ---------- 1. SystemConfig (config/system.yaml) ----------


import base64

DEFAULT_SYSTEM_ICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
    '<defs>'
    '<linearGradient id="kbBg" x1="0" y1="0" x2="1" y2="1">'
    '<stop offset="0%" stop-color="#2563eb"/>'
    '<stop offset="55%" stop-color="#0284c7"/>'
    '<stop offset="100%" stop-color="#10b981"/>'
    '</linearGradient>'
    '</defs>'
    '<rect width="64" height="64" rx="16" fill="url(#kbBg)"/>'
    '<path d="M16 22c0-2.2 1.8-4 4-4h9c3 0 5 1.8 5 4.5V46c-1.8-1.5-4-2.2-6.5-2.2H20c-2.2 0-4-1.8-4-4V22z" fill="#ffffff" fill-opacity="0.95"/>'
    '<path d="M48 22c0-2.2-1.8-4-4-4h-9c-3 0-5 1.8-5 4.5V46c1.8-1.5 4-2.2 6.5-2.2H44c2.2 0 4-1.8 4-4V22z" fill="#e0f2fe" fill-opacity="0.92"/>'
    '<circle cx="48" cy="17" r="6" fill="#fbbf24"/>'
    '<path d="M48 12.5l1.2 3.3 3.3 1.2-3.3 1.2-1.2 3.3-1.2-3.3-3.3-1.2 3.3-1.2z" fill="#ffffff"/>'
    '</svg>'
)

DEFAULT_SYSTEM_ICON_DATA_URL = (
    "data:image/svg+xml;base64,"
    + base64.b64encode(DEFAULT_SYSTEM_ICON_SVG.encode("utf-8")).decode("ascii")
)

_ALLOWED_ICON_PREFIXES = (
    "data:image/png;base64,",
    "data:image/jpeg;base64,",
    "data:image/jpg;base64,",
    "data:image/webp;base64,",
    "data:image/svg+xml;base64,",
    "data:image/x-icon;base64,",
)
MAX_ICON_DATA_URL_LEN = 350_000  # ~256 KB binary image after base64


class SystemConfig(BaseModel):
    """Shared brand metadata consumed by both kb-server and kb-agent."""

    id: str = Field(default="general", description="实例唯一标识")
    name: str = Field(default="本地智能知识库助手", description="页面主标题与品牌名")
    subtitle: str = Field(default="本地权威循证检索与问答", description="页面副标题")
    disclaimer: str = Field(
        default="回答基于本地知识库生成，仅供辅助参考。",
        description="页面底部免责声明",
    )
    icon_base64: str = Field(
        default=DEFAULT_SYSTEM_ICON_DATA_URL,
        description="系统品牌图标（Base64 Data URL，存数据库热生效）",
    )

    @field_validator("icon_base64", mode="before")
    @classmethod
    def _validate_icon_base64(cls, v: Any) -> str:
        if v is None or str(v).strip() == "":
            return DEFAULT_SYSTEM_ICON_DATA_URL
        val = str(v).strip()
        if not val.startswith(_ALLOWED_ICON_PREFIXES):
            raise ValueError("系统图标仅支持 PNG / JPG / WebP / SVG / ICO 的 Base64 Data URL")
        if len(val) > MAX_ICON_DATA_URL_LEN:
            raise ValueError("系统图标体积过大，请控制在 250KB 以内")
        return val


# ---------- 2. ServerConfig (config/kb_server.yaml) ----------


class ServerStorageConfig(BaseModel):
    auth_db_path: str = "/app/data/server/auth.db"
    raw_docs_dir: str = "/app/data/raw_docs"
    jieba_dict_path: str = "/app/config/jieba_dict.txt"


class QdrantConfig(BaseModel):
    url: str = "http://localhost:6333"
    api_key: Optional[str] = None
    alias: str = "kb_active"
    initial_collection: str = "kb_active_v1"


class InfinityConfig(BaseModel):
    url: str = "http://localhost:7997"


class McpConfig(BaseModel):
    server_name: str = "local-kb"
    search_tool_name: str = "search_kb"
    tool_description: str = "在本地知识库中检索权威资料片段并返回出处页码。"


class CategoryRule(BaseModel):
    name: str = Field(..., min_length=1)
    keywords: list[str] = Field(default_factory=list)


class CustomTaggerRule(BaseModel):
    field: str = Field(..., min_length=1)
    default_value: str = Field(default="通用")
    patterns: dict[str, str] = Field(default_factory=dict)

    _compiled_patterns: list[tuple[str, re.Pattern[str]]] = PrivateAttr(default_factory=list)

    @model_validator(mode="after")
    def _compile_patterns(self) -> "CustomTaggerRule":
        compiled: list[tuple[str, re.Pattern[str]]] = []
        for label, pattern_str in self.patterns.items():
            try:
                compiled.append((label, re.compile(pattern_str)))
            except re.error as exc:
                raise ValueError(
                    f"custom_taggers 字段 '{self.field}' 标签 '{label}' 的正则表达式非法: {exc}"
                ) from exc
        self._compiled_patterns = compiled
        return self

    @property
    def compiled_patterns(self) -> list[tuple[str, re.Pattern[str]]]:
        return self._compiled_patterns


class TaxonomyConfig(BaseModel):
    default_category: str = "综合资料"
    categories: list[CategoryRule] = Field(default_factory=list)
    custom_taggers: list[CustomTaggerRule] = Field(default_factory=list)

    @field_validator("categories", "custom_taggers", mode="before")
    @classmethod
    def _none_to_empty_list(cls, v: Any) -> Any:
        return [] if v is None else v

    def all_category_names(self) -> list[str]:
        """Return ordered unique category names including default_category."""
        names: list[str] = []
        for item in self.categories:
            if item.name not in names:
                names.append(item.name)
        if self.default_category and self.default_category not in names:
            names.append(self.default_category)
        return names

    def tagger_default_map(self) -> dict[str, str]:
        """Return {field_name: default_value} for configured custom_taggers."""
        return {t.field: t.default_value for t in self.custom_taggers if t.default_value}


class AdminUiConfig(BaseModel):
    search_placeholder: str = "输入测试问题验证混合检索与重排效果..."


class ServerConfig(BaseModel):
    """Configuration consumed exclusively by kb-server and kb_ingest."""

    storage: ServerStorageConfig = Field(default_factory=ServerStorageConfig)
    qdrant: QdrantConfig = Field(default_factory=QdrantConfig)
    infinity: InfinityConfig = Field(default_factory=InfinityConfig)
    mcp: McpConfig = Field(default_factory=McpConfig)
    embed_query_instruction: str = DEFAULT_EMBED_QUERY_INSTRUCTION
    taxonomy: TaxonomyConfig = Field(default_factory=TaxonomyConfig)
    admin_ui: AdminUiConfig = Field(default_factory=AdminUiConfig)

    @field_validator("storage", "qdrant", "infinity", "mcp", "taxonomy", "admin_ui", mode="before")
    @classmethod
    def _none_section_to_empty_dict(cls, v: Any) -> Any:
        return {} if v is None else v


# ---------- 3. AgentConfig (config/kb_agent.yaml) ----------


class AgentStorageConfig(BaseModel):
    agent_db_path: str = "/app/data/agent_chat.db"


class UpstreamConfig(BaseModel):
    llm_base_url: str = "http://localhost:8081/v1"
    mcp_server_url: str = "http://localhost:8088/mcp/sse"


class ProfileFieldSchema(BaseModel):
    key: str = Field(..., min_length=1)
    label: str = Field(..., min_length=1)
    type: Literal["text", "select", "date", "textarea"] = "text"
    placeholder: str = ""
    options: list[str] = Field(default_factory=list)


class ProfileSchemaConfig(BaseModel):
    enabled: bool = False
    title: str = "个人偏好档案"
    stale_days: int = Field(default=0, ge=0)
    fields: list[ProfileFieldSchema] = Field(default_factory=list)

    @field_validator("fields", mode="before")
    @classmethod
    def _none_fields_to_empty_list(cls, v: Any) -> Any:
        return [] if v is None else v


class AgentPromptsConfig(BaseModel):
    role_instruction: str = (
        "你是一位专业、严谨的本地知识库顾问，严格依据检索到的本地权威资料回答问题。"
    )
    style_instruction: str = "表达结构清晰、分点呈现，结论先行。"
    rewrite_domain_hint: str = "将口语化追问改写为适合专业知识库检索的规范独立查询词。"


class IntentConfig(BaseModel):
    chitchat_patterns: list[str] = Field(default_factory=lambda: list(_DEFAULT_CHITCHAT_PATTERNS))

    _compiled_chitchat: list[re.Pattern[str]] = PrivateAttr(default_factory=list)

    @field_validator("chitchat_patterns", mode="before")
    @classmethod
    def _none_patterns_to_empty_list(cls, v: Any) -> Any:
        return [] if v is None else v

    @model_validator(mode="after")
    def _compile_chitchat(self) -> "IntentConfig":
        compiled: list[re.Pattern[str]] = []
        for idx, pattern_str in enumerate(self.chitchat_patterns):
            try:
                compiled.append(re.compile(pattern_str, re.IGNORECASE))
            except re.error as exc:
                raise ValueError(
                    f"intent.chitchat_patterns[{idx}] 正则表达式非法 ('{pattern_str}'): {exc}"
                ) from exc
        self._compiled_chitchat = compiled
        return self

    @property
    def compiled_chitchat_patterns(self) -> list[re.Pattern[str]]:
        return self._compiled_chitchat


class RedFlagRule(BaseModel):
    label: str = Field(..., min_length=1)
    pattern: str = Field(..., min_length=1)
    alert_title: str = Field(default="高风险安全提示")
    alert_message: str = Field(default="检测到高风险内容，请谨慎核实并及时寻求专业帮助。")
    must_contain_pattern: Optional[str] = None

    _compiled_pattern: Optional[re.Pattern[str]] = PrivateAttr(default=None)
    _compiled_must_contain: Optional[re.Pattern[str]] = PrivateAttr(default=None)

    @model_validator(mode="after")
    def _compile_rules(self) -> "RedFlagRule":
        try:
            self._compiled_pattern = re.compile(self.pattern)
        except re.error as exc:
            raise ValueError(
                f"guardrails.red_flag_rules '{self.label}' pattern 正则表达式非法: {exc}"
            ) from exc
        if self.must_contain_pattern:
            try:
                self._compiled_must_contain = re.compile(self.must_contain_pattern)
            except re.error as exc:
                raise ValueError(
                    f"guardrails.red_flag_rules '{self.label}' must_contain_pattern 正则表达式非法: {exc}"
                ) from exc
        else:
            self._compiled_must_contain = None
        return self

    @property
    def compiled_pattern(self) -> re.Pattern[str]:
        assert self._compiled_pattern is not None
        return self._compiled_pattern

    @property
    def compiled_must_contain(self) -> Optional[re.Pattern[str]]:
        return self._compiled_must_contain


class OutputWarningRule(BaseModel):
    label: str = Field(default="")
    pattern: str = Field(..., min_length=1)
    alert_title: str = Field(..., min_length=1)
    alert_message: str = Field(..., min_length=1)

    _compiled_pattern: Optional[re.Pattern[str]] = PrivateAttr(default=None)

    @model_validator(mode="after")
    def _compile_rule(self) -> "OutputWarningRule":
        try:
            self._compiled_pattern = re.compile(self.pattern)
        except re.error as exc:
            raise ValueError(
                f"guardrails.output_warning_rules '{self.label or self.alert_title}' pattern 正则表达式非法: {exc}"
            ) from exc
        return self

    @property
    def compiled_pattern(self) -> re.Pattern[str]:
        assert self._compiled_pattern is not None
        return self._compiled_pattern


class GuardrailsConfig(BaseModel):
    red_flag_rules: list[RedFlagRule] = Field(default_factory=list)
    output_warning_rules: list[OutputWarningRule] = Field(default_factory=list)

    @field_validator("red_flag_rules", "output_warning_rules", mode="before")
    @classmethod
    def _none_rules_to_empty_list(cls, v: Any) -> Any:
        return [] if v is None else v


class PresetCard(BaseModel):
    title: str = Field(..., min_length=1)
    prompt: str = Field(..., min_length=1)


class ChatUiConfig(BaseModel):
    welcome_title: str = "今天想检索什么知识？"
    welcome_subtitle: str = "优先检索本地权威资料并标注来源出处，支持多轮追问与原文溯源。"
    input_placeholder: str = "输入你的问题...（Enter 发送，Shift+Enter 换行）"
    preset_cards: list[PresetCard] = Field(
        default_factory=lambda: [
            PresetCard(
                title="快速上手",
                prompt="帮我总结知识库里最核心的参考资料有哪些？",
            )
        ]
    )

    @field_validator("preset_cards", mode="before")
    @classmethod
    def _none_cards_to_empty_list(cls, v: Any) -> Any:
        return [] if v is None else v


class AgentConfig(BaseModel):
    """Configuration consumed exclusively by kb-agent."""

    storage: AgentStorageConfig = Field(default_factory=AgentStorageConfig)
    upstream: UpstreamConfig = Field(default_factory=UpstreamConfig)
    profile_schema: ProfileSchemaConfig = Field(default_factory=ProfileSchemaConfig)
    prompts: AgentPromptsConfig = Field(default_factory=AgentPromptsConfig)
    intent: IntentConfig = Field(default_factory=IntentConfig)
    guardrails: GuardrailsConfig = Field(default_factory=GuardrailsConfig)
    chat_ui: ChatUiConfig = Field(default_factory=ChatUiConfig)

    @field_validator(
        "storage",
        "upstream",
        "profile_schema",
        "prompts",
        "intent",
        "guardrails",
        "chat_ui",
        mode="before",
    )
    @classmethod
    def _none_section_to_empty_dict(cls, v: Any) -> Any:
        return {} if v is None else v


# ---------- 4. Unified Dynamic Config (v2.1 Hot-Reload SSOT) ----------


def mask_secret(value: str) -> str:
    """Return a masked representation of an API key for UI display."""
    cleaned = (value or "").strip()
    if not cleaned:
        return ""
    if len(cleaned) <= 8:
        return "****"
    return f"{cleaned[:4]}****{cleaned[-4:]}"


def is_masked_secret(value: str) -> bool:
    """Return True if the submitted value looks like an unchanged masked secret."""
    cleaned = (value or "").strip()
    return "****" in cleaned


class RetrievalParamsConfig(BaseModel):
    """Runtime retrieval and offline chunking parameters."""

    default_top_k: int = Field(default=5, ge=1, le=20)
    low_confidence_threshold: float = Field(default=0.25, ge=0.0, le=1.0)
    prefetch_limit: int = Field(default=30, ge=5, le=100)
    parent_chunk_size: int = Field(default=1000, ge=200, le=4000)
    child_chunk_size: int = Field(default=280, ge=80, le=1000)
    child_chunk_overlap: int = Field(default=50, ge=0, le=300)


class LlmRuntimeConfig(BaseModel):
    """Hot-reloadable external shared LLM connection settings."""

    base_url: str = Field(default="http://host.docker.internal:8081/v1", min_length=1)
    model_name: str = Field(default="Qwen3-8B-Q4_K_M", min_length=1)
    request_timeout: float = Field(default=120.0, ge=10.0, le=600.0)


class WebSearchConfig(BaseModel):
    """External authoritative web search configuration (off by default)."""

    enabled: bool = False
    trigger_mode: Literal["parallel", "fallback", "manual"] = "parallel"
    provider: Literal["searxng", "duckduckgo", "tavily", "serper", "bocha"] = "searxng"
    api_key: str = ""
    endpoint_url: str = "http://host.docker.internal:8082"
    allowed_domains: list[str] = Field(default_factory=list)
    domain_mode: Literal["strict", "prefer"] = "strict"
    max_results: int = Field(default=4, ge=1, le=10)
    timeout_seconds: float = Field(default=8.0, ge=2.0, le=30.0)
    fetch_page_snippet: bool = True
    fetch_timeout_seconds: float = Field(default=4.0, ge=1.0, le=15.0)
    max_snippet_chars: int = Field(default=1500, ge=300, le=4000)

    @field_validator("allowed_domains", mode="before")
    @classmethod
    def _clean_domains(cls, v: Any) -> list[str]:
        if v is None:
            return []
        if isinstance(v, str):
            raw_items = re.split(r"[\n,;，；\s]+", v)
        elif isinstance(v, list):
            raw_items = [str(item) for item in v]
        else:
            return []
        cleaned: list[str] = []
        seen: set[str] = set()
        for item in raw_items:
            host = item.strip().lower()
            host = re.sub(r"^https?://", "", host)
            host = host.split("/", 1)[0].strip(".")
            if host and host not in seen:
                seen.add(host)
                cleaned.append(host)
        return cleaned


class UnifiedDynamicConfig(BaseModel):
    """Single source of truth for all hot-reloadable business/runtime settings."""

    system: SystemConfig = Field(default_factory=SystemConfig)
    admin_ui: AdminUiConfig = Field(default_factory=AdminUiConfig)
    taxonomy: TaxonomyConfig = Field(default_factory=TaxonomyConfig)
    retrieval: RetrievalParamsConfig = Field(default_factory=RetrievalParamsConfig)
    llm: LlmRuntimeConfig = Field(default_factory=LlmRuntimeConfig)
    web_search: WebSearchConfig = Field(default_factory=WebSearchConfig)
    profile_schema: ProfileSchemaConfig = Field(default_factory=ProfileSchemaConfig)
    prompts: AgentPromptsConfig = Field(default_factory=AgentPromptsConfig)
    intent: IntentConfig = Field(default_factory=IntentConfig)
    guardrails: GuardrailsConfig = Field(default_factory=GuardrailsConfig)
    chat_ui: ChatUiConfig = Field(default_factory=ChatUiConfig)

    @field_validator(
        "system",
        "admin_ui",
        "taxonomy",
        "retrieval",
        "llm",
        "web_search",
        "profile_schema",
        "prompts",
        "intent",
        "guardrails",
        "chat_ui",
        mode="before",
    )
    @classmethod
    def _none_section_to_empty_dict(cls, v: Any) -> Any:
        return {} if v is None else v

    def to_agent_config(self, base_agent: Optional[AgentConfig] = None) -> AgentConfig:
        """Project unified config into an AgentConfig view."""
        base = base_agent or AgentConfig()
        return AgentConfig(
            storage=base.storage.model_copy(deep=True),
            upstream=UpstreamConfig(
                llm_base_url=self.llm.base_url,
                mcp_server_url=base.upstream.mcp_server_url,
            ),
            profile_schema=self.profile_schema.model_copy(deep=True),
            prompts=self.prompts.model_copy(deep=True),
            intent=self.intent.model_copy(deep=True),
            guardrails=self.guardrails.model_copy(deep=True),
            chat_ui=self.chat_ui.model_copy(deep=True),
        )

    def to_server_config(self, base_server: Optional[ServerConfig] = None) -> ServerConfig:
        """Project unified config into a ServerConfig view preserving static infra."""
        base = base_server or ServerConfig()
        return ServerConfig(
            storage=base.storage.model_copy(deep=True),
            qdrant=base.qdrant.model_copy(deep=True),
            infinity=base.infinity.model_copy(deep=True),
            embed_query_instruction=base.embed_query_instruction,
            mcp=base.mcp.model_copy(deep=True),
            taxonomy=self.taxonomy.model_copy(deep=True),
            admin_ui=self.admin_ui.model_copy(deep=True),
        )

    def masked_dict(self) -> dict[str, Any]:
        """Return JSON-serializable dict with sensitive keys masked for UI display."""
        data = self.model_dump(mode="json")
        data["web_search"]["api_key"] = mask_secret(self.web_search.api_key)
        return data


# ---------- Loaders ----------


def load_system_config(config_dir: Optional[Path] = None) -> SystemConfig:
    """Load config/system.yaml with graceful fallback to generic defaults."""
    base = resolve_config_dir(config_dir)
    data = _load_yaml_dict(base / "system.yaml")
    return SystemConfig.model_validate(data)


def load_server_config(
    config_dir: Optional[Path] = None,
    *,
    load_dotenv_file: bool = True,
    dotenv_path: Optional[Path] = None,
) -> ServerConfig:
    """Load config/kb_server.yaml and apply .env / os.environ overrides."""
    base = resolve_config_dir(config_dir)
    data = _load_yaml_dict(base / "kb_server.yaml")
    cfg = ServerConfig.model_validate(data)

    dotenv_vals = (
        _parse_dotenv_file(dotenv_path or (Path.cwd() / ".env"))
        if load_dotenv_file
        else {}
    )

    if val := _get_env_value("AUTH_DB_PATH", dotenv_vals):
        cfg.storage.auth_db_path = val
    if val := _get_env_value("RAW_DOCS_DIR", dotenv_vals):
        cfg.storage.raw_docs_dir = val
    if val := (
        _get_env_value("JIEBA_DICT_PATH", dotenv_vals)
        or _get_env_value("PEDIATRIC_DICT_PATH", dotenv_vals)
    ):
        cfg.storage.jieba_dict_path = val

    if val := _get_env_value("QDRANT_URL", dotenv_vals):
        cfg.qdrant.url = val
    if val := _get_env_value("QDRANT_API_KEY", dotenv_vals):
        cfg.qdrant.api_key = val
    elif cfg.qdrant.api_key == "":
        cfg.qdrant.api_key = None
    if val := _get_env_value("QDRANT_ALIAS", dotenv_vals):
        cfg.qdrant.alias = val
    if val := _get_env_value("QDRANT_INITIAL_COLLECTION", dotenv_vals):
        cfg.qdrant.initial_collection = val

    if val := _get_env_value("INFINITY_URL", dotenv_vals):
        cfg.infinity.url = val
    if val := _get_env_value("QUERY_INSTRUCTION", dotenv_vals):
        cfg.embed_query_instruction = val

    return cfg


def load_agent_config(
    config_dir: Optional[Path] = None,
    *,
    load_dotenv_file: bool = True,
    dotenv_path: Optional[Path] = None,
) -> AgentConfig:
    """Load config/kb_agent.yaml and apply .env / os.environ overrides."""
    base = resolve_config_dir(config_dir)
    data = _load_yaml_dict(base / "kb_agent.yaml")
    cfg = AgentConfig.model_validate(data)

    dotenv_vals = (
        _parse_dotenv_file(dotenv_path or (Path.cwd() / ".env"))
        if load_dotenv_file
        else {}
    )

    if val := _get_env_value("AGENT_DB_PATH", dotenv_vals):
        cfg.storage.agent_db_path = val
    if val := _get_env_value("LLM_BASE_URL", dotenv_vals):
        cfg.upstream.llm_base_url = val
    if val := _get_env_value("MCP_SERVER_URL", dotenv_vals):
        cfg.upstream.mcp_server_url = val

    return cfg


@lru_cache
def get_system_config() -> SystemConfig:
    """Return cached SystemConfig instance."""
    return load_system_config()


@lru_cache
def get_server_config() -> ServerConfig:
    """Return cached ServerConfig instance."""
    return load_server_config()


@lru_cache
def get_agent_config() -> AgentConfig:
    """Return cached AgentConfig instance."""
    return load_agent_config()


def clear_config_caches() -> None:
    """Clear cached configuration instances (useful for tests)."""
    get_system_config.cache_clear()
    get_server_config.cache_clear()
    get_agent_config.cache_clear()
