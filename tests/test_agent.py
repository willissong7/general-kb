"""Unit tests for v2.0 config-driven kb_agent: storage, migration, guards, prompts, and 7-node StateGraph."""

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import aiosqlite

from kb_agent.graph import _ThinkStreamSplitter, build_agent_graph
from kb_agent.guards import (
    classify_intent,
    detect_high_risk,
    enforce_safety_warning,
    evaluate_safety_alerts,
    is_low_confidence_output,
    parse_citations_from_tool_output,
    split_thinking_and_content,
)
from kb_agent.main import ChatRequest
from kb_agent.prompts import (
    GENERIC_EVIDENCE_SKELETON,
    PROFILE_MAX_CHARS,
    build_rewrite_prompt,
    build_system_prompt,
    format_user_profile,
)
from kb_agent.storage import AgentStorage
from kb_common.app_config import (
    AgentConfig,
    AgentPromptsConfig,
    GuardrailsConfig,
    OutputWarningRule,
    ProfileFieldSchema,
    ProfileSchemaConfig,
    RedFlagRule,
)
from kb_server.auth import AuthStorage


def _sample_parenting_agent_config() -> AgentConfig:
    return AgentConfig(
        profile_schema=ProfileSchemaConfig(
            enabled=True,
            title="宝宝档案",
            stale_days=30,
            fields=[
                ProfileFieldSchema(key="age_stage", label="月龄段", type="select", options=["0-3月", "6-12月"]),
                ProfileFieldSchema(key="weight_kg", label="体重(kg)", type="text"),
                ProfileFieldSchema(key="allergies", label="过敏史", type="textarea"),
            ],
        ),
        prompts=AgentPromptsConfig(
            role_instruction="你是一位严谨的育儿知识库顾问。",
            style_instruction="分点呈现，结论先行。",
            rewrite_domain_hint="改写为规范儿科检索词。",
        ),
        guardrails=GuardrailsConfig(
            red_flag_rules=[
                RedFlagRule(
                    label="惊厥/抽搐",
                    pattern=r"(热性惊厥|抽搐|惊厥)",
                    alert_title="儿科急症就医提示",
                    alert_message="请立即前往医院儿科急诊就诊。",
                    must_contain_pattern=r"(就医|医院|急诊|120)",
                ),
                RedFlagRule(
                    label="呼吸异常",
                    pattern=r"(呼吸困难|嘴唇发紫)",
                    alert_title="儿科急症就医提示",
                    alert_message="请立即前往医院儿科急诊就诊。",
                    must_contain_pattern=r"(就医|医院|急诊|120)",
                ),
            ],
            output_warning_rules=[
                OutputWarningRule(
                    label="用药剂量",
                    pattern=r"(\d+\s*ml|阿莫西林)",
                    alert_title="用药剂量核对提醒",
                    alert_message="请遵医嘱核对体重与说明书剂量。",
                )
            ],
        ),
    )


def test_prompts_profile_truncation_and_rewrite():
    cfg = _sample_parenting_agent_config()
    profile = {
        "data": {"age_stage": "6-12月", "weight_kg": "8.5", "allergies": "牛奶蛋白"},
        "is_stale": True,
    }
    prompt = build_system_prompt(
        user_profile=profile,
        fast_mode=True,
        low_confidence=True,
        is_emergency=True,
        red_flags=["惊厥/抽搐"],
        agent_config=cfg,
    )
    assert prompt.startswith("/no_think")
    assert GENERIC_EVIDENCE_SKELETON in prompt
    assert "你是一位严谨的育儿知识库顾问" in prompt
    assert "月龄段：6-12月" in prompt
    assert "体重(kg)：8.5" in prompt
    assert "过敏史：牛奶蛋白" in prompt
    assert "30 天未更新" in prompt
    assert "惊厥/抽搐" in prompt
    assert "系统强约束 — 低置信度拒答" in prompt

    # Verify 600-char Token protection on oversized profile
    huge_profile = {"data": {"allergies": "测试" * 500}}
    formatted = format_user_profile(huge_profile, cfg.profile_schema)
    assert len(formatted) <= PROFILE_MAX_CHARS
    assert formatted.endswith("…")

    rw = build_rewrite_prompt(
        query="那它能和布洛芬交替吃吗？",
        history=[{"role": "user", "content": "宝宝发烧可以吃对乙酰氨基酚吗"}],
        user_profile=profile,
        payload_schema={"age_stage": "keyword"},
        retry_reason="未命中",
        agent_config=cfg,
    )
    assert rw.startswith("/no_think")
    assert "对乙酰氨基酚" in rw
    assert "age_stage" in rw
    assert "未命中" in rw


def test_config_driven_guards_and_generic_citation_parsing():
    cfg = _sample_parenting_agent_config()
    assert classify_intent("你好！", agent_config=cfg)[0] == "chitchat"
    intent, flags = classify_intent("宝宝发烧39.5度突然抽搐呼吸困难", agent_config=cfg)
    assert intent == "high_risk"
    assert "惊厥/抽搐" in flags
    assert "呼吸异常" in flags
    assert detect_high_risk("6个月辅食添加顺序", agent_config=cfg) is False

    # Same alert_title should merge into one critical card + warning card for dosage
    alerts = evaluate_safety_alerts(
        answer="每次吃 5ml 阿莫西林。",
        query="宝宝发烧抽搐呼吸困难",
        agent_config=cfg,
    )
    crit = [a for a in alerts if a["level"] == "critical"]
    warn = [a for a in alerts if a["level"] == "warning"]
    assert len(crit) == 1
    assert "惊厥/抽搐" in crit[0]["title"] and "呼吸异常" in crit[0]["title"]
    assert len(warn) == 1

    # must_contain_pattern fallback banner
    banner = enforce_safety_warning("物理降温。", "宝宝热性惊厥", agent_config=cfg)
    assert banner is not None and "儿科急症就医提示" in banner
    assert enforce_safety_warning("请立即去医院急诊。", "宝宝热性惊厥", agent_config=cfg) is None

    # Empty guardrails (e.g. cooking domain) should silently skip
    cooking_cfg = AgentConfig()
    assert classify_intent("大火爆炒宫保鸡丁抽搐", agent_config=cooking_cfg) == ("domain_rag", [])
    assert evaluate_safety_alerts(answer="加 5ml 生抽", query="宫保鸡丁", agent_config=cooking_cfg) == []

    # Generic '| 标签:' citation parsing (plus legacy '| 月龄:' compatibility)
    sample_tool = (
        "[1] 来源: 川菜大全 | 章节: 第2章 热菜 | 页码: P.88 | 分类: 热菜 | 标签: cuisine=川菜; spice=中辣 | 得分: 0.9123\n"
        "宫保鸡丁需大火快炒。\n\n---\n\n"
        "[2] 来源: 崔玉涛育儿百科 | 页码: P.542 | 月龄: 6-12月 | 得分: 0.8500\n"
        "注意补充水分。"
    )
    cits = parse_citations_from_tool_output(sample_tool)
    assert len(cits) == 2
    assert cits[0]["page"] == "P.88"
    assert cits[0]["extra_fields"] == {"cuisine": "川菜", "spice": "中辣"}
    assert cits[1]["extra_fields"] == {"标签": "6-12月"}
    assert is_low_confidence_output(sample_tool, cits) is False
    assert is_low_confidence_output("[LOW_CONFIDENCE] 未命中", []) is True

    th, ans = split_thinking_and_content("<think>先分析</think>\n\n建议多喝水。")
    assert th == "先分析"
    assert ans == "建议多喝水。"


def test_think_stream_splitter():
    sp = _ThinkStreamSplitter()
    events = []
    for chunk in ["<thi", "nk>推理1", "推理2</th", "ink>\n\n最终", "答案"]:
        events.extend(sp.feed(chunk))
    events.extend(sp.flush())
    thinking = "".join(t for k, t in events if k == "thinking")
    answer = "".join(t for k, t in events if k == "token")
    assert thinking == "推理1推理2"
    assert answer == "最终答案"


def test_legacy_baby_profiles_smooth_migration_and_stale_days(tmp_path: Path):
    async def _run():
        db_path = tmp_path / "agent_chat.db"
        old_ts = (datetime.now(timezone.utc) - timedelta(days=45)).isoformat()
        async with aiosqlite.connect(str(db_path)) as conn:
            await conn.execute(
                """
                CREATE TABLE baby_profiles (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL DEFAULT '',
                    age_stage TEXT NOT NULL DEFAULT '',
                    birth_date TEXT NOT NULL DEFAULT '',
                    weight_kg TEXT NOT NULL DEFAULT '',
                    allergies TEXT NOT NULL DEFAULT '',
                    feeding_mode TEXT NOT NULL DEFAULT '',
                    notes TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                )
                """
            )
            await conn.execute(
                """
                INSERT INTO baby_profiles (id, name, age_stage, weight_kg, allergies, updated_at)
                VALUES ('usr-1', '团子', '6-12月', '8.5', '牛奶蛋白', ?)
                """,
                (old_ts,),
            )
            await conn.execute(
                """
                INSERT INTO baby_profiles (id, name, age_stage, weight_kg, allergies, updated_at)
                VALUES ('usr-2', '米粒', '1-3岁', '11.0', '', ?)
                """,
                (old_ts,),
            )
            # Pre-seed user_profiles with usr-1 already customized to test partial migration
            await conn.execute(
                """
                CREATE TABLE user_profiles (
                    user_id TEXT PRIMARY KEY,
                    data_json TEXT NOT NULL DEFAULT '{}',
                    updated_at TEXT NOT NULL
                )
                """
            )
            await conn.execute(
                """
                INSERT INTO user_profiles (user_id, data_json, updated_at)
                VALUES ('usr-1', '{"name": "团子", "age_stage": "6-12月"}', ?)
                """,
                (old_ts,),
            )
            await conn.commit()

        st = AgentStorage(db_path, stale_days=30)
        await st.initialize()
        prof = await st.get_profile("usr-1")
        assert prof["data"]["name"] == "团子"
        assert prof["data"]["age_stage"] == "6-12月"
        assert prof["is_stale"] is True

        # Partial migration must still migrate usr-2 without overwriting usr-1
        prof2 = await st.get_profile("usr-2")
        assert prof2["data"]["name"] == "米粒"
        assert prof2["data"]["age_stage"] == "1-3岁"

        # stale_days=0 disables staleness
        prof_no_stale = await st.get_profile("usr-1", stale_days=0)
        assert prof_no_stale["is_stale"] is False
        await st.close()

    asyncio.run(_run())


def test_dual_sqlite_domain_separation_and_isolation(tmp_path: Path):
    async def _run():
        auth_st = AuthStorage(tmp_path / "auth.db")
        chat_st = AgentStorage(tmp_path / "agent_chat.db", stale_days=30)
        await auth_st.initialize()
        await chat_st.initialize()

        users = await auth_st.list_users()
        by_name = {u["username"]: u for u in users}
        assert set(by_name.keys()) == {"willis", "nami"}
        assert by_name["willis"]["role"] == "admin"

        auth_w = await auth_st.authenticate("willis", "123456")
        assert auth_w is not None
        willis, w_token = auth_w
        assert (await auth_st.get_user_by_token(w_token))["username"] == "willis"

        updated_w = await auth_st.change_password(willis["id"], "123456", "willis_new_pwd")
        assert updated_w["must_change_password"] is False

        auth_n = await auth_st.authenticate("nami", "123456")
        assert auth_n is not None
        nami, _ = auth_n

        await chat_st.update_profile(user_id=willis["id"], data={"name": "小宝A", "age_stage": "6-12月"})
        await chat_st.update_profile(user_id=nami["id"], data={"name": "小宝B", "age_stage": "1-3岁"})
        assert (await chat_st.get_profile(willis["id"]))["data"]["name"] == "小宝A"
        assert (await chat_st.get_profile(nami["id"]))["data"]["name"] == "小宝B"

        s_w = await chat_st.create_session(user_id=willis["id"], title="爸爸的咨询")
        s_n = await chat_st.create_session(user_id=nami["id"], title="妈妈的咨询")
        m1 = await chat_st.add_message(session_id=s_w["id"], role="user", content="测试提问")
        m2 = await chat_st.add_message(session_id=s_w["id"], role="assistant", content="测试回答")

        assert len(await chat_st.list_sessions(user_id=willis["id"])) == 1
        assert len(await chat_st.list_sessions(user_id=nami["id"])) == 1
        assert await chat_st.get_session(s_w["id"], user_id=nami["id"]) is None
        assert await chat_st.set_message_feedback(m2["id"], "up", user_id=nami["id"]) is False
        assert await chat_st.set_message_feedback(m2["id"], "up", user_id=willis["id"]) is True

        assert await chat_st.truncate_messages_from(s_w["id"], m1["id"]) == 2
        assert await chat_st.delete_session(s_w["id"], user_id=willis["id"]) is True
        assert await chat_st.delete_session(s_n["id"], user_id=nami["id"]) is True
        await auth_st.close()
        await chat_st.close()

    asyncio.run(_run())


def test_7_node_stategraph_dynamic_filter_bridging_and_crag_relaxation():
    class FakeLLM:
        def __init__(self, reply: str) -> None:
            self.reply = reply

        async def ainvoke(self, _messages):
            return SimpleNamespace(content=self.reply)

    async def _run():
        retrieve_calls = []

        async def fake_retrieve(q, col, filters, top_k):
            retrieve_calls.append((q, col, filters, top_k))
            return "[LOW_CONFIDENCE] 未检索到相关内容"

        cfg = _sample_parenting_agent_config()
        graph = build_agent_graph(
            llm=FakeLLM("你好！"),
            retrieve_fn=fake_retrieve,
            rewrite_llm=FakeLLM("改写词"),
            agent_config=cfg,
        )

        # 1. Chitchat bypasses MCP retrieval
        res_chat = await graph.ainvoke(
            {
                "query": "你好",
                "history": [],
                "user_profile": {},
                "custom_schema": {"age_stage": "keyword"},
                "collection_name": None,
                "fast_mode": True,
                "intent": "domain_rag",
                "red_flags": [],
                "rewritten_query": "",
                "search_filters": {},
                "retrieval_attempts": 0,
                "retry_reason": "",
                "raw_tool_output": "",
                "citations": [],
                "evidence_text": "",
                "low_confidence": False,
                "trimmed_messages": [],
                "thinking": "",
                "answer": "",
                "safety_alerts": [],
                "safety_banner": None,
            }
        )
        assert res_chat["intent"] == "chitchat"
        assert len(retrieve_calls) == 0

        # 2. Low-confidence triggers CRAG retry once: attempt 1 bridges profile -> custom_schema, attempt 2 relaxes filters
        res_crag = await graph.ainvoke(
            {
                "query": "非常罕见的遗传代谢病护理",
                "history": [],
                "user_profile": {"data": {"age_stage": "6-12月", "allergies": "牛奶"}},
                "custom_schema": {"age_stage": "keyword"},
                "collection_name": None,
                "fast_mode": True,
                "intent": "domain_rag",
                "red_flags": [],
                "rewritten_query": "",
                "search_filters": {},
                "retrieval_attempts": 0,
                "retry_reason": "",
                "raw_tool_output": "",
                "citations": [],
                "evidence_text": "",
                "low_confidence": False,
                "trimmed_messages": [],
                "thinking": "",
                "answer": "",
                "safety_alerts": [],
                "safety_banner": None,
            }
        )
        assert res_crag["retrieval_attempts"] == 2
        assert len(retrieve_calls) == 2
        assert retrieve_calls[0][2] == {"age_stage": "6-12月"}  # only indexed custom_schema key bridged
        assert retrieve_calls[1][2] is None  # attempt 2 relaxes filters
        assert res_crag["low_confidence"] is True

    asyncio.run(_run())


def test_chat_request_defaults():
    req = ChatRequest(query="测试检索")
    assert req.fast_mode is True
    assert req.session_id is None
