"""Explicit 7-node LangGraph StateGraph with config-driven guardrails & Qdrant schema bridging."""

import asyncio
import json
import logging
from typing import Any, AsyncIterator, Awaitable, Callable, Literal, Optional, TypedDict

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from mcp import ClientSession
from mcp.client.sse import sse_client

from kb_agent.config import AgentSettings
from kb_agent.guards import (
    IntentType,
    classify_intent,
    enforce_safety_warning,
    evaluate_safety_alerts,
    is_low_confidence_output,
    parse_citations_from_tool_output,
    split_thinking_and_content,
)
from kb_agent.prompts import build_rewrite_prompt, build_system_prompt
from kb_common.app_config import AgentConfig, WebSearchConfig, get_agent_config
from kb_common.web_search import WebSearchResult, search_web_sources

logger = logging.getLogger("kb_agent.graph")

MAX_RETRIEVAL_ATTEMPTS = 2
MAX_HISTORY_TURNS = 6
MAX_HISTORY_CHAR_BUDGET = 4200


class AgentState(TypedDict):
    """Explicit state tracked across the 7-node LangGraph StateGraph."""

    query: str
    history: list[dict[str, str]]
    user_profile: dict[str, Any]
    custom_schema: dict[str, str]
    collection_name: Optional[str]
    fast_mode: bool

    intent: IntentType
    red_flags: list[str]
    rewritten_query: str
    search_filters: dict[str, Any]
    retrieval_attempts: int
    retry_reason: str

    raw_tool_output: str
    citations: list[dict[str, Any]]
    evidence_text: str
    web_evidence_text: str
    web_search_note: str
    web_citations: list[dict[str, Any]]
    enable_web_search: bool
    low_confidence: bool

    trimmed_messages: list[AnyMessage]
    thinking: str
    answer: str
    safety_alerts: list[dict[str, str]]
    safety_banner: Optional[str]


# Backward-compatible alias
ParentingAgentState = AgentState

RetrieveFn = Callable[
    [str, Optional[str], Optional[dict[str, Any]], int],
    Awaitable[str],
]


def _extract_mcp_text(result: Any) -> str:
    """Extract plain text from an MCP CallToolResult."""
    content = getattr(result, "content", result)
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            text = getattr(item, "text", None)
            if text is None and isinstance(item, dict):
                text = item.get("text")
            parts.append(str(text if text is not None else item))
        return "\n".join(parts)
    return str(content or "")


def _clean_rewritten_query(raw: str, fallback: str) -> str:
    """Strip think tags, quotes, and prefixes from LLM rewritten query."""
    _, cleaned = split_thinking_and_content(raw or "")
    cleaned = cleaned.strip().strip('"').strip("'").strip("“”")
    for prefix in ("独立检索词：", "独立检索词:", "检索词：", "检索词:"):
        if cleaned.startswith(prefix):
            cleaned = cleaned[len(prefix) :].strip()
    if not cleaned or len(cleaned) > 80:
        return fallback
    return cleaned


def _derive_filters_from_profile_and_schema(
    user_profile: Optional[dict[str, Any]],
    custom_schema: Optional[dict[str, str]],
) -> dict[str, Any]:
    """Dynamically bridge user_profile values onto matching Qdrant indexed custom_schema fields."""
    if not user_profile or not custom_schema:
        return {}
    raw_data = user_profile.get("data") if isinstance(user_profile.get("data"), dict) else user_profile
    filters: dict[str, Any] = {}
    for field_name in custom_schema.keys():
        val = raw_data.get(field_name)
        if val is None:
            continue
        if isinstance(val, str):
            val = val.strip()
            if not val:
                continue
        filters[field_name] = val
    return filters


def build_agent_graph(
    *,
    llm: ChatOpenAI,
    retrieve_fn: RetrieveFn,
    rewrite_llm: Optional[ChatOpenAI] = None,
    agent_config: Optional[AgentConfig] = None,
    web_search_config: Optional[WebSearchConfig] = None,
):
    """Build and compile the explicit 7-node LangGraph StateGraph.

    Topology:
      START -> intent_router
        -- (chitchat) -------------------> context_budget -> answer_gen -> safety_guard -> END
        -- (domain_rag / high_risk) -----> query_rewrite -> mcp_retrieve -> evidence_grader
             -- (low_confidence & attempts < 2) -> query_rewrite (CRAG retry loop)
             -- (pass or circuit breaker) -------> context_budget -> answer_gen -> safety_guard -> END
    """
    cfg = agent_config or get_agent_config()
    ws_cfg = web_search_config or WebSearchConfig()
    rewriter = rewrite_llm or llm

    async def intent_router(state: AgentState) -> dict[str, Any]:
        """Node 1: Config-driven intent routing + high-risk red-flag pre-check."""
        intent, red_flags = classify_intent(state["query"], agent_config=cfg)
        return {
            "intent": intent,
            "red_flags": red_flags,
            "retrieval_attempts": 0,
            "retry_reason": "",
        }

    def route_after_intent(state: AgentState) -> Literal["context_budget", "query_rewrite"]:
        if state["intent"] == "chitchat":
            return "context_budget"
        return "query_rewrite"

    async def query_rewrite(state: AgentState) -> dict[str, Any]:
        """Node 2: Multi-turn coreference resolution, dynamic filter bridging & CRAG retry."""
        query = state["query"].strip()
        history = state.get("history") or []
        attempts = state.get("retrieval_attempts", 0)
        retry_reason = state.get("retry_reason", "")
        user_profile = state.get("user_profile") or {}
        custom_schema = state.get("custom_schema") or {}

        derived_filters = (
            _derive_filters_from_profile_and_schema(user_profile, custom_schema)
            if attempts == 0
            else {}
        )

        # Fast-path on turn 1 if no history and not retrying (saves an LLM roundtrip)
        if attempts == 0 and len(history) == 0 and len(query) <= 36:
            return {"rewritten_query": query, "search_filters": derived_filters}

        prompt = build_rewrite_prompt(
            query=query,
            history=history,
            user_profile=user_profile,
            payload_schema=custom_schema,
            retry_reason=retry_reason,
            agent_config=cfg,
        )
        try:
            resp = await rewriter.ainvoke([HumanMessage(content=prompt)])
            rewritten = _clean_rewritten_query(str(resp.content or ""), fallback=query)
        except Exception:
            rewritten = query
        return {"rewritten_query": rewritten, "search_filters": derived_filters}

    async def mcp_retrieve(state: AgentState) -> dict[str, Any]:
        """Node 3: Dual-source retrieval (Local MCP Sub-Agent + parallel Web Sub-Agent when enabled)."""
        attempt = state.get("retrieval_attempts", 0) + 1
        search_q = state.get("rewritten_query") or state["query"]

        # On CRAG retry #2, relax filters & widen top_k to maximize recall
        effective_filters = (state.get("search_filters") or None) if attempt == 1 else None
        top_k = 5 if attempt == 1 else 8

        should_parallel_web = (
            attempt == 1
            and ws_cfg.enabled
            and (
                (ws_cfg.trigger_mode == "parallel" and state.get("enable_web_search", True))
                or (ws_cfg.trigger_mode == "manual" and state.get("enable_web_search", False))
            )
        )

        if should_parallel_web:
            raw_output, web_res = await asyncio.gather(
                retrieve_fn(
                    search_q,
                    state.get("collection_name") or None,
                    effective_filters,
                    top_k,
                ),
                search_web_sources(search_q, ws_cfg),
            )
            web_cits = [
                {
                    "index": item.citation_id,
                    "source_type": "web",
                    "source": item.domain,
                    "title": item.title,
                    "url": item.url,
                    "chapter": item.title,
                    "page": item.domain,
                    "snippet": item.snippet,
                    "score": None,
                }
                for item in web_res.items
            ]
            return {
                "retrieval_attempts": attempt,
                "raw_tool_output": raw_output,
                "web_citations": web_cits,
                "web_search_note": web_res.note,
            }

        raw_output = await retrieve_fn(
            search_q,
            state.get("collection_name") or None,
            effective_filters,
            top_k,
        )
        return {
            "retrieval_attempts": attempt,
            "raw_tool_output": raw_output,
        }

    async def evidence_grader(state: AgentState) -> dict[str, Any]:
        """Node 4: Fuse local & web citations, grade confidence, and run fallback web search if configured."""
        raw_text = state.get("raw_tool_output", "")
        local_cits = parse_citations_from_tool_output(raw_text)
        local_low_conf = is_low_confidence_output(raw_text, local_cits)

        web_cits: list[dict[str, Any]] = list(state.get("web_citations") or [])
        web_note = state.get("web_search_note") or ""

        # Fallback mode: only call Web Sub-Agent when local retrieval failed on final attempt
        if (
            local_low_conf
            and ws_cfg.enabled
            and ws_cfg.trigger_mode == "fallback"
            and state.get("enable_web_search", True)
            and not web_cits
            and state.get("retrieval_attempts", 0) >= MAX_RETRIEVAL_ATTEMPTS
        ):
            search_q = state.get("rewritten_query") or state["query"]
            web_res: WebSearchResult = await search_web_sources(search_q, ws_cfg)
            web_note = web_res.note
            web_cits = [
                {
                    "index": item.citation_id,
                    "source_type": "web",
                    "source": item.domain,
                    "title": item.title,
                    "url": item.url,
                    "chapter": item.title,
                    "page": item.domain,
                    "snippet": item.snippet,
                    "score": None,
                }
                for item in web_res.items
            ]

        has_web = len(web_cits) > 0
        merged_cits: list[dict[str, Any]] = []
        local_lines: list[str] = []
        for idx, c in enumerate(local_cits, start=1):
            label = f"L{idx}" if has_web else str(c.get("index", idx))
            item = {**c, "index": label, "source_type": "local"}
            merged_cits.append(item)
            loc = " | ".join(p for p in [c.get("source", ""), c.get("chapter", ""), c.get("page", "")] if p)
            local_lines.append(f"[{label}] ({loc})\n{c.get('snippet', '')}")

        web_lines: list[str] = []
        for wc in web_cits:
            merged_cits.append(wc)
            web_lines.append(f"[{wc['index']}] ({wc['source']} | {wc['title']} | {wc['url']})\n{wc['snippet']}")

        effective_low_conf = local_low_conf and not has_web
        retry_reason = ""
        if effective_low_conf:
            retry_reason = "未命中片段或重排置信度过低"

        return {
            "citations": merged_cits,
            "web_citations": web_cits,
            "evidence_text": "\n\n".join(local_lines),
            "web_evidence_text": "\n\n".join(web_lines),
            "web_search_note": web_note,
            "low_confidence": effective_low_conf,
            "retry_reason": retry_reason,
        }

    def route_after_grader(state: AgentState) -> Literal["query_rewrite", "context_budget"]:
        if state.get("low_confidence") and state.get("retrieval_attempts", 0) < MAX_RETRIEVAL_ATTEMPTS:
            return "query_rewrite"
        return "context_budget"

    async def context_budget(state: AgentState) -> dict[str, Any]:
        """Node 5: Trim multi-turn history to fit local 8192-token window cleanly."""
        sys_prompt = build_system_prompt(
            user_profile=state.get("user_profile"),
            fast_mode=state.get("fast_mode", True),
            low_confidence=state.get("low_confidence", False),
            is_emergency=state.get("intent") == "high_risk",
            red_flags=state.get("red_flags"),
            evidence_text=state.get("evidence_text", ""),
            web_evidence_text=state.get("web_evidence_text", ""),
            is_chitchat=state.get("intent") == "chitchat",
            agent_config=cfg,
        )

        # Keep at most last MAX_HISTORY_TURNS*2 messages within character budget
        history = state.get("history") or []
        recent = history[-(MAX_HISTORY_TURNS * 2) :]
        selected: list[AnyMessage] = []
        used_chars = 0
        for item in reversed(recent):
            text = (item.get("content") or "").strip()
            if not text:
                continue
            clipped = text[:1200]
            if used_chars + len(clipped) > MAX_HISTORY_CHAR_BUDGET:
                break
            used_chars += len(clipped)
            if item.get("role") == "user":
                selected.append(HumanMessage(content=clipped))
            else:
                selected.append(AIMessage(content=clipped))
        selected.reverse()

        trimmed: list[AnyMessage] = [
            SystemMessage(content=sys_prompt),
            *selected,
            HumanMessage(content=state["query"]),
        ]
        return {"trimmed_messages": trimmed}

    async def answer_gen(state: AgentState) -> dict[str, Any]:
        """Node 6: Streamed LLM answer generation."""
        resp = await llm.ainvoke(state["trimmed_messages"])
        raw = str(resp.content or "")
        thinking, answer = split_thinking_and_content(raw)
        return {"thinking": thinking, "answer": answer}

    async def safety_guard(state: AgentState) -> dict[str, Any]:
        """Node 7: Config-driven safety alert cards & must_contain_pattern fallback banner."""
        answer = state.get("answer", "")
        alerts = evaluate_safety_alerts(
            answer=answer,
            query=state["query"],
            agent_config=cfg,
        )
        banner = enforce_safety_warning(
            answer=answer,
            query=state["query"],
            agent_config=cfg,
        )
        return {
            "safety_alerts": alerts,
            "safety_banner": banner,
        }

    builder = StateGraph(AgentState)
    builder.add_node("intent_router", intent_router)
    builder.add_node("query_rewrite", query_rewrite)
    builder.add_node("mcp_retrieve", mcp_retrieve)
    builder.add_node("evidence_grader", evidence_grader)
    builder.add_node("context_budget", context_budget)
    builder.add_node("answer_gen", answer_gen)
    builder.add_node("safety_guard", safety_guard)

    builder.add_edge(START, "intent_router")
    builder.add_conditional_edges(
        "intent_router",
        route_after_intent,
        {"context_budget": "context_budget", "query_rewrite": "query_rewrite"},
    )
    builder.add_edge("query_rewrite", "mcp_retrieve")
    builder.add_edge("mcp_retrieve", "evidence_grader")
    builder.add_conditional_edges(
        "evidence_grader",
        route_after_grader,
        {"query_rewrite": "query_rewrite", "context_budget": "context_budget"},
    )
    builder.add_edge("context_budget", "answer_gen")
    builder.add_edge("answer_gen", "safety_guard")
    builder.add_edge("safety_guard", END)

    return builder.compile()


# Backward-compatible alias
build_parenting_graph = build_agent_graph


class _ThinkStreamSplitter:
    """Incremental parser separating <think>...</think> tokens from visible markdown tokens."""

    def __init__(self) -> None:
        self._buf = ""
        self._in_think = False
        self._seen_any_answer = False

    def feed(self, chunk: str) -> list[tuple[str, str]]:
        """Consume a token chunk and return a list of ('thinking'|'token', text) pairs."""
        self._buf += chunk
        out: list[tuple[str, str]] = []

        while self._buf:
            if not self._in_think:
                idx = self._buf.find("<think>")
                if idx != -1:
                    before = self._buf[:idx]
                    if before:
                        out.append(("token", before))
                        self._seen_any_answer = True
                    self._buf = self._buf[idx + len("<think>") :]
                    self._in_think = True
                    continue
                partial = _partial_tag_suffix(self._buf, "<think>")
                emit_len = len(self._buf) - partial
                if emit_len > 0:
                    text = self._buf[:emit_len]
                    if not self._seen_any_answer:
                        text = text.lstrip("\r\n")
                    if text:
                        out.append(("token", text))
                        self._seen_any_answer = True
                    self._buf = self._buf[emit_len:]
                break
            else:
                idx = self._buf.find("</think>")
                if idx != -1:
                    think_part = self._buf[:idx]
                    if think_part:
                        out.append(("thinking", think_part))
                    self._buf = self._buf[idx + len("</think>") :]
                    self._in_think = False
                    continue
                partial = _partial_tag_suffix(self._buf, "</think>")
                emit_len = len(self._buf) - partial
                if emit_len > 0:
                    out.append(("thinking", self._buf[:emit_len]))
                    self._buf = self._buf[emit_len:]
                break
        return out

    def flush(self) -> list[tuple[str, str]]:
        if not self._buf:
            return []
        kind = "thinking" if self._in_think else "token"
        text = self._buf
        self._buf = ""
        if kind == "token" and not self._seen_any_answer:
            text = text.lstrip("\r\n")
        return [(kind, text)] if text else []


def _partial_tag_suffix(buf: str, tag: str) -> int:
    max_len = min(len(buf), len(tag) - 1)
    for k in range(max_len, 0, -1):
        if buf.endswith(tag[:k]):
            return k
    return 0


async def _fetch_kb_schema_via_mcp(
    session: ClientSession,
    collection_name: Optional[str] = None,
) -> tuple[str, dict[str, str]]:
    """Discover real search_tool_name and custom indexed fields via MCP get_kb_schema()."""
    search_tool_name = "search_kb"
    custom_fields: dict[str, str] = {}
    try:
        args: dict[str, Any] = {}
        if collection_name:
            args["collection_name"] = collection_name
        res = await session.call_tool("get_kb_schema", arguments=args)
        raw = _extract_mcp_text(res)
        data = json.loads(raw)
        if isinstance(data, dict):
            if data.get("search_tool_name"):
                search_tool_name = str(data["search_tool_name"])
            cf = data.get("custom_fields")
            if isinstance(cf, dict):
                custom_fields = {str(k): str(v) for k, v in cf.items()}
    except Exception as exc:
        logger.warning("Failed to fetch get_kb_schema via MCP (%s); using fallback", exc)
    return search_tool_name, custom_fields


async def stream_agent_events(
    *,
    query: str,
    history: list[dict[str, str]],
    user_profile: Optional[dict[str, Any]] = None,
    baby_profile: Optional[dict[str, Any]] = None,
    settings: AgentSettings,
    agent_config: Optional[AgentConfig] = None,
    web_search_config: Optional[WebSearchConfig] = None,
    enable_web_search: Optional[bool] = None,
    collection_name: Optional[str] = None,
    fast_mode: bool = True,
) -> AsyncIterator[dict[str, object]]:
    """Run the LangGraph StateGraph over MCP SSE + optional Web Sub-Agent and yield SSE events."""
    cfg = agent_config or get_agent_config()
    ws_cfg = web_search_config or WebSearchConfig()
    effective_web_flag = (
        enable_web_search
        if enable_web_search is not None
        else (ws_cfg.enabled and ws_cfg.trigger_mode != "manual")
    )
    effective_profile = user_profile if user_profile is not None else (baby_profile or {})

    effective_api_key = (settings.llm_api_key or "").strip() or "local-no-key"
    llm = ChatOpenAI(
        base_url=settings.llm_base_url,
        api_key=effective_api_key,
        model=settings.llm_model_name,
        temperature=0.2,
        streaming=True,
        timeout=settings.request_timeout,
    )
    rewrite_llm = ChatOpenAI(
        base_url=settings.llm_base_url,
        api_key=effective_api_key,
        model=settings.llm_model_name,
        temperature=0.0,
        streaming=False,
        timeout=min(settings.request_timeout, 30.0),
    )

    async with sse_client(settings.mcp_server_url) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            search_tool_name, custom_schema = await _fetch_kb_schema_via_mcp(
                session, collection_name=collection_name
            )

            async def _mcp_retrieve_fn(
                search_query: str,
                col_name: Optional[str],
                filters: Optional[dict[str, Any]],
                top_k: int,
            ) -> str:
                args: dict[str, Any] = {"query": search_query, "top_k": top_k}
                if col_name:
                    args["collection_name"] = col_name
                if filters:
                    args["filters"] = filters
                res = await session.call_tool(search_tool_name, arguments=args)
                return _extract_mcp_text(res)

            graph = build_agent_graph(
                llm=llm,
                retrieve_fn=_mcp_retrieve_fn,
                rewrite_llm=rewrite_llm,
                agent_config=cfg,
                web_search_config=ws_cfg,
            )

            inputs: AgentState = {
                "query": query,
                "history": history,
                "user_profile": effective_profile,
                "custom_schema": custom_schema,
                "collection_name": collection_name,
                "fast_mode": fast_mode,
                "intent": "domain_rag",
                "red_flags": [],
                "rewritten_query": query,
                "search_filters": {},
                "retrieval_attempts": 0,
                "retry_reason": "",
                "raw_tool_output": "",
                "citations": [],
                "evidence_text": "",
                "web_evidence_text": "",
                "web_search_note": "",
                "web_citations": [],
                "enable_web_search": bool(effective_web_flag),
                "low_confidence": False,
                "trimmed_messages": [],
                "thinking": "",
                "answer": "",
                "safety_alerts": [],
                "safety_banner": None,
            }

            splitter = _ThinkStreamSplitter()
            last_citations: list[dict[str, Any]] = []

            async for event in graph.astream_events(inputs, version="v2"):
                kind = event.get("event")
                node_name = event.get("metadata", {}).get("langgraph_node", "")
                evt_name = event.get("name", "")

                if kind == "on_chain_start" and evt_name in {
                    "intent_router",
                    "query_rewrite",
                    "mcp_retrieve",
                    "evidence_grader",
                    "answer_gen",
                    "safety_guard",
                }:
                    labels = {
                        "intent_router": "理解问题与安全预检",
                        "query_rewrite": "上下文理解与检索词改写",
                        "mcp_retrieve": (
                            "并行检索本地知识库与权威网络"
                            if (ws_cfg.enabled and effective_web_flag and ws_cfg.trigger_mode in ("parallel", "manual"))
                            else "检索本地知识库"
                        ),
                        "evidence_grader": "评估检索证据置信度",
                        "answer_gen": "综合证据生成解答",
                        "safety_guard": "执行安全合规校验",
                    }
                    yield {
                        "type": "step",
                        "node": evt_name,
                        "status": "running",
                        "label": labels[evt_name],
                        "detail": "",
                    }

                elif kind == "on_chain_end" and evt_name == "intent_router":
                    out = event.get("data", {}).get("output") or {}
                    if isinstance(out, dict):
                        intent = out.get("intent", "domain_rag")
                        flags = out.get("red_flags") or []
                        detail = (
                            f"命中高风险预检：{'、'.join(flags)}"
                            if intent == "high_risk"
                            else ("日常对话" if intent == "chitchat" else "知识库专业检索")
                        )
                        yield {
                            "type": "step",
                            "node": "intent_router",
                            "status": "done",
                            "label": "理解问题与安全预检",
                            "detail": detail,
                        }

                elif kind == "on_chain_end" and evt_name == "query_rewrite":
                    out = event.get("data", {}).get("output") or {}
                    if isinstance(out, dict):
                        rq = out.get("rewritten_query", query)
                        yield {
                            "type": "step",
                            "node": "query_rewrite",
                            "status": "done",
                            "label": "检索词改写",
                            "detail": f"检索词：{rq}",
                        }

                elif kind == "on_chain_end" and evt_name == "mcp_retrieve":
                    out = event.get("data", {}).get("output") or {}
                    if isinstance(out, dict):
                        local_cnt = len(parse_citations_from_tool_output(str(out.get("raw_tool_output") or "")))
                        web_cnt = len(out.get("web_citations") or [])
                        detail = (
                            f"本地召回 {local_cnt} 条 · 网络召回 {web_cnt} 条"
                            if web_cnt > 0
                            else f"本地知识库召回 {local_cnt} 条候选"
                        )
                        yield {
                            "type": "step",
                            "node": "mcp_retrieve",
                            "status": "done",
                            "label": "并行检索本地知识库与权威网络" if web_cnt > 0 else "检索本地知识库",
                            "detail": detail,
                        }

                elif kind == "on_chain_end" and evt_name == "evidence_grader":
                    out = event.get("data", {}).get("output") or {}
                    if isinstance(out, dict):
                        cits = out.get("citations") or []
                        low_c = bool(out.get("low_confidence"))
                        web_note = out.get("web_search_note") or ""
                        local_cnt = sum(1 for c in cits if c.get("source_type", "local") != "web")
                        web_cnt = sum(1 for c in cits if c.get("source_type") == "web")
                        last_citations = cits
                        if cits and not low_c:
                            if web_cnt > 0:
                                detail = f"本地命中 {local_cnt} 条 · 权威网络命中 {web_cnt} 条"
                            elif web_note and "降级" in web_note:
                                detail = f"本地命中 {local_cnt} 条（{web_note}）"
                            else:
                                detail = f"命中 {local_cnt} 条高置信参考"
                        else:
                            detail = (
                                f"置信度不足（{web_note}）"
                                if web_note
                                else "置信度不足，尝试放宽条件重查或启用保守拒答"
                            )
                        yield {
                            "type": "step",
                            "node": "evidence_grader",
                            "status": "done",
                            "label": "双源证据融合评估" if (web_cnt > 0 or ws_cfg.enabled) else "知识库证据评估",
                            "detail": detail,
                        }
                        if cits:
                            yield {"type": "citations", "items": cits}

                elif kind == "on_chat_model_stream" and node_name == "answer_gen":
                    chunk = event.get("data", {}).get("chunk")
                    content = getattr(chunk, "content", "") if chunk else ""
                    if content:
                        for part_kind, part_text in splitter.feed(content):
                            yield {"type": part_kind, "content": part_text}

                elif kind == "on_chain_end" and evt_name == "answer_gen":
                    for part_kind, part_text in splitter.flush():
                        yield {"type": part_kind, "content": part_text}
                    yield {
                        "type": "step",
                        "node": "answer_gen",
                        "status": "done",
                        "label": "综合证据生成解答",
                        "detail": "内容生成完成",
                    }

                elif kind == "on_chain_end" and evt_name == "safety_guard":
                    out = event.get("data", {}).get("output") or {}
                    if isinstance(out, dict):
                        banner = out.get("safety_banner")
                        if banner:
                            yield {"type": "token", "content": banner}
                        alerts = out.get("safety_alerts") or []
                        if alerts:
                            yield {"type": "safety_alert", "alerts": alerts}
                        yield {
                            "type": "step",
                            "node": "safety_guard",
                            "status": "done",
                            "label": "安全合规校验",
                            "detail": (
                                f"已附加 {len(alerts)} 条安全提醒"
                                if alerts
                                else f"校验通过 · 引用 {len(last_citations)} 处来源"
                            ),
                        }
