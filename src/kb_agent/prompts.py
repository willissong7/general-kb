"""Config-driven prompt assembly for the 7-node LangGraph agent with Token budget protection."""

from typing import Any, Optional

from kb_common.app_config import AgentConfig, ProfileSchemaConfig, get_agent_config

PROFILE_MAX_CHARS = 600

GENERIC_EVIDENCE_SKELETON = """必须严格遵守以下循证工作规范：
1. 【严格循证】回答专业问题时，必须优先以【知识库检索证据】为依据，严禁凭空编造具体数据、参数或结论。
2. 【明确引用】引用知识库内容时，请在句末使用简洁角标（如 `[1]`、`[2]`）与下方证据编号对应，并自然说明依据来源。
3. 【低置信诚实拒答】若系统提示“本地知识库未命中可靠证据”，必须如实告知用户“本地知识库暂未收录该问题的直接依据”，严禁强行编造或猜测细节。"""

_META_PROFILE_KEYS = frozenset({"id", "user_id", "updated_at", "is_stale", "data"})


def _extract_profile_data(profile: Optional[dict[str, Any]]) -> dict[str, Any]:
    if not profile:
        return {}
    if isinstance(profile.get("data"), dict):
        return profile["data"]
    return {k: v for k, v in profile.items() if k not in _META_PROFILE_KEYS}


def format_user_profile(
    profile: Optional[dict[str, Any]],
    profile_schema: Optional[ProfileSchemaConfig] = None,
    max_chars: int = PROFILE_MAX_CHARS,
) -> str:
    """Format user profile into a concise context block, skipping empty fields and capping length."""
    data = _extract_profile_data(profile)
    if not data:
        return ""

    label_map: dict[str, str] = {}
    ordered_keys: list[str] = []
    if profile_schema and profile_schema.fields:
        for field in profile_schema.fields:
            label_map[field.key] = field.label
            ordered_keys.append(field.key)

    for key in data.keys():
        if key not in ordered_keys:
            ordered_keys.append(key)

    parts: list[str] = []
    for key in ordered_keys:
        raw_val = data.get(key)
        if raw_val is None:
            continue
        val_str = str(raw_val).strip()
        if not val_str:
            continue
        label = label_map.get(key, key)
        parts.append(f"{label}：{val_str}")

    if not parts:
        return ""

    joined = "；".join(parts)
    if max_chars > 0 and len(joined) > max_chars:
        return joined[: max_chars - 1].rstrip("；;，, ") + "…"
    return joined


def format_baby_profile(
    profile: Optional[dict[str, Any]],
    profile_schema: Optional[ProfileSchemaConfig] = None,
    max_chars: int = PROFILE_MAX_CHARS,
) -> str:
    """Backward-compatible alias for format_user_profile."""
    return format_user_profile(profile, profile_schema=profile_schema, max_chars=max_chars)


def build_rewrite_prompt(
    *,
    query: str,
    history: list[dict[str, str]],
    user_profile: Optional[dict[str, Any]] = None,
    baby_profile: Optional[dict[str, Any]] = None,
    payload_schema: Optional[dict[str, str]] = None,
    retry_reason: str = "",
    agent_config: Optional[AgentConfig] = None,
) -> str:
    """Build a fast /no_think prompt to rewrite conversational queries into standalone search queries."""
    cfg = agent_config or get_agent_config()
    recent = history[-6:]
    hist_lines = []
    for m in recent:
        role_label = "用户" if m.get("role") == "user" else "助手"
        text = (m.get("content") or "").strip().replace("\n", " ")[:200]
        if text:
            hist_lines.append(f"{role_label}: {text}")
    hist_block = "\n".join(hist_lines) if hist_lines else "（无历史对话）"

    effective_profile = user_profile if user_profile is not None else baby_profile
    profile_block = format_user_profile(effective_profile, cfg.profile_schema)

    retry_hint = ""
    if retry_reason:
        retry_hint = (
            f"\n注意：上一轮检索未命中高质量结果（原因：{retry_reason}）。"
            "请换用更通用的领域核心专业名词或同义词重新提炼检索词，避免过于口语化或过长。"
        )

    profile_section = f"【{cfg.profile_schema.title}】{profile_block}\n" if profile_block else ""
    schema_section = ""
    if payload_schema:
        fields_str = "、".join(sorted(payload_schema.keys()))
        schema_section = f"【知识库可用过滤字段】{fields_str}\n"

    return (
        "/no_think\n"
        f"你是本地知识库检索词改写器。{cfg.prompts.rewrite_domain_hint}\n"
        "请结合对话上下文与用户档案，把用户当前问题改写为一条适合向量+BM25混合检索的简洁独立中文检索词（Standalone Query）。\n"
        "规则：\n"
        "1. 消解“它/这个/那种/那怎么办”等代词，补全核心主题词。\n"
        "2. 只输出最终改写后的检索词本身，不要输出解释、引号或前缀，长度控制在 6~30 个汉字。\n"
        f"{retry_hint}\n\n"
        f"{profile_section}"
        f"{schema_section}"
        f"【近期对话】\n{hist_block}\n"
        f"【当前提问】{query}\n"
        "【独立检索词】"
    )


def build_system_prompt(
    *,
    user_profile: Optional[dict[str, Any]] = None,
    baby_profile: Optional[dict[str, Any]] = None,
    fast_mode: bool = True,
    low_confidence: bool = False,
    is_emergency: bool = False,
    red_flags: Optional[list[str]] = None,
    evidence_text: str = "",
    web_evidence_text: str = "",
    is_chitchat: bool = False,
    agent_config: Optional[AgentConfig] = None,
) -> str:
    """Assemble runtime system prompt combining AgentConfig prompts with dual-source evidence."""
    cfg = agent_config or get_agent_config()
    parts: list[str] = []
    if fast_mode:
        parts.append("/no_think")

    parts.append(cfg.prompts.role_instruction)
    parts.append(GENERIC_EVIDENCE_SKELETON)
    if cfg.prompts.style_instruction:
        parts.append(f"【表达风格与要求】{cfg.prompts.style_instruction}")

    effective_profile = user_profile if user_profile is not None else baby_profile
    profile_summary = format_user_profile(effective_profile, cfg.profile_schema)
    if profile_summary:
        parts.append(f"\n【当前{cfg.profile_schema.title}】：{profile_summary}")
        if effective_profile and effective_profile.get("is_stale") and cfg.profile_schema.stale_days > 0:
            parts.append(
                f"（提示：该{cfg.profile_schema.title}已超过 {cfg.profile_schema.stale_days} 天未更新，如涉及时效性判断请提醒用户核对最新信息。）"
            )

    if is_emergency:
        flags_str = "、".join(red_flags or ["高风险内容"])
        parts.append(
            f"\n【高风险安全预检命中】：检测到高风险信号（{flags_str}）。"
            "请在回答最前面用醒目条理给出风险提示与专业处置建议，切勿轻描淡写。"
        )

    has_local = bool(evidence_text.strip())
    has_web = bool(web_evidence_text.strip())

    if is_chitchat:
        parts.append("\n【当前意图】：日常寒暄或使用咨询，请亲切简洁地回复，并引导用户提出具体问题。")
    elif has_local and has_web:
        parts.append(
            "\n【双源融合规范】：你同时收到了本地权威知识库证据（角标 `[L1]`、`[L2]`）与外部权威网站补充证据（角标 `[W1]`、`[W2]`）。\n"
            "1. 引用对应依据时必须在句末标注准确角标（本地用 `[L1]`，网络用 `[W1]`），让用户清晰分辨出处。\n"
            "2. 若网络信息与本地权威知识库存在冲突，优先采信本地知识库并如实向用户说明差异。\n\n"
            f"【本地知识库证据】：\n{evidence_text}\n\n"
            f"【权威网络补充证据】：\n{web_evidence_text}"
        )
    elif has_web and not has_local:
        parts.append(
            "\n【外部权威网络补充】：本地知识库暂未命中直接依据，以下为经白名单过滤后的权威网络资料。"
            "请在回答开头温和说明“本地知识库暂未收录直接依据，以下内容整理自外部权威网站”，并在句末使用 `[W1]`、`[W2]` 标注出处：\n"
            f"{web_evidence_text}"
        )
    elif low_confidence or not has_local:
        parts.append(
            "\n【系统强约束 — 低置信度拒答】：本地知识库经检索未命中高置信度直接依据。"
            "你必须如实说明“本地知识库暂未收录该问题的直接依据”，严禁凭空编造具体数据或强行拼凑结论。"
        )
    else:
        parts.append(
            "\n【知识库检索证据】（请严格基于以下编号片段作答，并在正文中用 [1]、[2] 标注引用）：\n"
            f"{evidence_text}"
        )

    return "\n".join(parts)
