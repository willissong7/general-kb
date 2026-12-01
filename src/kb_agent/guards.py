"""Config-driven intent routing, pluggable safety guardrails, citation parsing, and think-tag parsing."""

import re
from typing import Any, Literal, Optional

from kb_common.app_config import AgentConfig, RedFlagRule, get_agent_config

IntentType = Literal["chitchat", "high_risk", "domain_rag"]

_CITATION_HEADER_RE = re.compile(
    r"^\[(\d+)\]\s*来源:\s*(?P<source>[^|]+?)"
    r"(?:\s*\|\s*章节:\s*(?P<chapter>[^|]+?))?"
    r"(?:\s*\|\s*页码:\s*(?P<page>[^|]+?))?"
    r"(?:\s*\|\s*分类:\s*(?P<category>[^|]+?))?"
    r"(?:\s*\|\s*(?:标签|月龄):\s*(?P<tags>[^|]+?))?"
    r"(?:\s*\|\s*得分:\s*(?P<score>[0-9.]+))?\s*$"
)


def match_red_flag_rules(
    query: str,
    agent_config: Optional[AgentConfig] = None,
) -> list[RedFlagRule]:
    """Return all configured red_flag_rules matching query (pure text regex, zero profile coupling)."""
    cfg = agent_config or get_agent_config()
    text = query or ""
    matched: list[RedFlagRule] = []
    for rule in cfg.guardrails.red_flag_rules:
        if rule.compiled_pattern.search(text):
            matched.append(rule)
    return matched


def detect_red_flags(
    query: str,
    agent_config: Optional[AgentConfig] = None,
) -> list[str]:
    """Return matched red-flag rule labels for query."""
    return [r.label for r in match_red_flag_rules(query, agent_config=agent_config)]


def detect_high_risk(
    query: str,
    agent_config: Optional[AgentConfig] = None,
) -> bool:
    """Return True if any configured red-flag rule matches query."""
    return len(match_red_flag_rules(query, agent_config=agent_config)) > 0


def classify_intent(
    query: str,
    agent_config: Optional[AgentConfig] = None,
) -> tuple[IntentType, list[str]]:
    """Classify query into chitchat, high_risk, or domain_rag using AgentConfig."""
    cfg = agent_config or get_agent_config()
    text = (query or "").strip()
    for pat in cfg.intent.compiled_chitchat_patterns:
        if pat.match(text):
            return "chitchat", []
    flags = detect_red_flags(text, agent_config=cfg)
    if flags:
        return "high_risk", flags
    return "domain_rag", []


def _parse_tags_dict(tags_raw: str) -> dict[str, str]:
    """Parse 'k1=v1; k2=v2' or legacy '6-12月' tag string into a clean dict."""
    raw = (tags_raw or "").strip()
    if not raw:
        return {}
    if "=" not in raw:
        return {"标签": raw}
    parsed: dict[str, str] = {}
    for seg in raw.split(";"):
        seg = seg.strip()
        if not seg:
            continue
        if "=" in seg:
            k, v = seg.split("=", 1)
            k, v = k.strip(), v.strip()
            if k and v:
                parsed[k] = v
        else:
            parsed[seg] = seg
    return parsed


def parse_citations_from_tool_output(tool_text: str) -> list[dict[str, Any]]:
    """Parse structured citation items from search_kb MCP formatted text."""
    if not tool_text:
        return []
    blocks = [b.strip() for b in tool_text.split("\n\n---\n\n") if b.strip()]
    citations: list[dict[str, Any]] = []
    for block in blocks:
        if block.startswith("[LOW_CONFIDENCE]"):
            continue
        lines = block.splitlines()
        if not lines:
            continue
        match = _CITATION_HEADER_RE.match(lines[0].strip())
        if not match:
            continue
        snippet = "\n".join(lines[1:]).strip()
        try:
            score_val = float(match.group("score")) if match.group("score") else 0.0
        except ValueError:
            score_val = 0.0
        tags_raw = (match.group("tags") or "").strip()
        citations.append(
            {
                "index": int(match.group(1)),
                "source": (match.group("source") or "").strip(),
                "chapter": (match.group("chapter") or "").strip(),
                "page": (match.group("page") or "").strip(),
                "category": (match.group("category") or "").strip(),
                "tags": tags_raw,
                "extra_fields": _parse_tags_dict(tags_raw),
                "score": round(score_val, 4),
                "snippet": snippet,
            }
        )
    return citations


def is_low_confidence_output(tool_text: str, citations: Optional[list[dict[str, Any]]] = None) -> bool:
    """Return True if MCP retrieval output indicates low confidence or empty hit."""
    if not tool_text:
        return True
    if "[LOW_CONFIDENCE]" in tool_text or "未检索到相关内容" in tool_text:
        return True
    if citations is not None and len(citations) == 0:
        return True
    return False


def evaluate_safety_alerts(
    *,
    answer: str,
    query: str,
    agent_config: Optional[AgentConfig] = None,
) -> list[dict[str, str]]:
    """Generate structured critical/warning alert cards from AgentConfig.guardrails."""
    cfg = agent_config or get_agent_config()
    alerts: list[dict[str, str]] = []

    # 1. Input red_flag_rules -> red 'critical' cards (merge cards sharing the same alert_title)
    matched_red = match_red_flag_rules(query, agent_config=cfg)
    grouped_critical: dict[str, dict[str, Any]] = {}
    for rule in matched_red:
        title = rule.alert_title
        if title not in grouped_critical:
            grouped_critical[title] = {"labels": [], "message": rule.alert_message}
        if rule.label not in grouped_critical[title]["labels"]:
            grouped_critical[title]["labels"].append(rule.label)

    for title, info in grouped_critical.items():
        labels_str = "、".join(info["labels"])
        alerts.append(
            {
                "level": "critical",
                "title": f"{title}（命中：{labels_str}）",
                "message": info["message"],
            }
        )

    # 2. Output output_warning_rules -> amber 'warning' cards
    ans_text = answer or ""
    seen_warn_titles: set[str] = set()
    for rule in cfg.guardrails.output_warning_rules:
        if rule.compiled_pattern.search(ans_text) and rule.alert_title not in seen_warn_titles:
            seen_warn_titles.add(rule.alert_title)
            alerts.append(
                {
                    "level": "warning",
                    "title": rule.alert_title,
                    "message": rule.alert_message,
                }
            )

    return alerts


def enforce_safety_warning(
    answer: str,
    query: str,
    agent_config: Optional[AgentConfig] = None,
) -> Optional[str]:
    """Return markdown fallback banner if matched red-flag rule requires a pattern missing from answer."""
    cfg = agent_config or get_agent_config()
    matched_red = match_red_flag_rules(query, agent_config=cfg)
    if not matched_red:
        return None

    ans_text = answer or ""
    missing_banners: list[str] = []
    seen_titles: set[str] = set()
    for rule in matched_red:
        must_re = rule.compiled_must_contain
        if must_re is None:
            continue
        if not must_re.search(ans_text) and rule.alert_title not in seen_titles:
            seen_titles.add(rule.alert_title)
            missing_banners.append(f"⚠️ **【{rule.alert_title}】**：{rule.alert_message}")

    if not missing_banners:
        return None
    return "\n\n---\n" + "\n\n".join(missing_banners)


def split_thinking_and_content(text: str) -> tuple[str, str]:
    """Split Qwen3 <think>...</think> reasoning block from visible markdown answer."""
    if not text:
        return "", ""
    match = re.search(r"<think>(.*?)</think>", text, flags=re.DOTALL)
    if not match:
        return "", text.strip()
    thinking = match.group(1).strip()
    answer = (text[: match.start()] + text[match.end() :]).strip()
    return thinking, answer
