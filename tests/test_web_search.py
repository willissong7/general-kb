"""Unit tests for Stage 3: WebSearch allowlist, SSRF guard, timeout degradation, and dual-source prompts."""

from __future__ import annotations

import asyncio
import pytest

from kb_agent.prompts import build_system_prompt
from kb_common.app_config import WebSearchConfig
from kb_common.web_search import (
    WebEvidenceItem,
    _post_filter_items,
    domain_matches_allowlist,
    enrich_items_with_page_content,
    extract_clean_text_from_html,
    is_safe_public_url,
    search_web_sources,
)


def test_ssrf_and_allowlist_guards():
    assert is_safe_public_url("https://www.who.int/news/item/1") is True
    assert is_safe_public_url("http://127.0.0.1:8081/v1/models") is False
    assert is_safe_public_url("http://10.0.0.5/internal") is False
    assert is_safe_public_url("http://169.254.169.254/latest/meta-data") is False
    assert is_safe_public_url("http://host.docker.internal:8081") is False
    assert is_safe_public_url("file:///etc/passwd") is False

    assert domain_matches_allowlist("https://www.who.int/a", ["who.int"]) is True
    assert domain_matches_allowlist("https://sub.aap.org/b", ["aap.org"]) is True
    assert domain_matches_allowlist("https://evil-who.int.com/a", ["who.int"]) is False


def test_post_filter_strict_vs_prefer():
    raw = [
        WebEvidenceItem(title="Random Blog", url="https://spam.example.com/1", domain="", snippet="bad"),
        WebEvidenceItem(title="WHO Guide", url="https://www.who.int/guide", domain="", snippet="good"),
        WebEvidenceItem(title="Localhost", url="http://127.0.0.1/secret", domain="", snippet="ssrf"),
    ]
    strict_cfg = WebSearchConfig(enabled=True, allowed_domains=["who.int"], domain_mode="strict")
    strict_res = _post_filter_items(raw, strict_cfg)
    assert len(strict_res) == 1
    assert strict_res[0].citation_id == "W1"
    assert strict_res[0].domain == "who.int"

    prefer_cfg = WebSearchConfig(enabled=True, allowed_domains=["who.int"], domain_mode="prefer")
    prefer_res = _post_filter_items(raw, prefer_cfg)
    assert [i.domain for i in prefer_res] == ["who.int", "spam.example.com"]


@pytest.mark.asyncio
async def test_web_search_disabled_and_timeout_degrade(monkeypatch):
    disabled_res = await search_web_sources("发热护理", WebSearchConfig(enabled=False))
    assert disabled_res.status == "disabled"
    assert disabled_res.items == []

    async def _slow_provider(_query, _cfg):
        await asyncio.sleep(5.0)
        return []

    monkeypatch.setitem(__import__("kb_common.web_search", fromlist=["_PROVIDERS"])._PROVIDERS, "duckduckgo", _slow_provider)
    cfg = WebSearchConfig(enabled=True, provider="duckduckgo", timeout_seconds=2.0)
    # Override timeout attribute directly to keep unit test fast
    cfg.__dict__["timeout_seconds"] = 0.05
    timeout_res = await search_web_sources("发热护理", cfg)
    assert timeout_res.ok is False
    assert timeout_res.status == "timeout"
    assert "降级" in timeout_res.note


def test_dual_source_prompt_assembly():
    p = build_system_prompt(
        evidence_text="[L1] (育儿百科 | P.12)\n本地内容",
        web_evidence_text="[W1] (who.int | Fever Guide | https://who.int/f)\n网络内容",
    )
    assert "双源融合规范" in p
    assert "[L1]" in p and "[W1]" in p
    assert "优先采信本地知识库" in p


def test_extract_clean_text_from_html_strips_noise():
    html = """
    <html><head><style>.x{color:red}</style><script>alert(1)</script></head>
    <body>
      <nav>首页 | 导航栏 | 登录</nav>
      <article>
        <h1>婴幼儿发热安全退烧指南</h1>
        <p>当宝宝体温超过38.5度且伴随明显不适时，可根据当前实际体重选择对乙酰氨基酚或布洛芬。</p>
        <p>切勿使用酒精擦浴或阿司匹林给儿童退烧，保持室内通风并补充水分。</p>
      </article>
      <footer>版权所有 © 2026</footer>
    </body></html>
    """
    cleaned = extract_clean_text_from_html(html, max_chars=500)
    assert "婴幼儿发热安全退烧指南" in cleaned
    assert "对乙酰氨基酚" in cleaned
    assert "alert(1)" not in cleaned
    assert "导航栏" not in cleaned
    assert "版权所有" not in cleaned


@pytest.mark.asyncio
async def test_enrich_items_handles_success_and_silent_fallback(monkeypatch):
    async def _fake_fetch(url: str, **_kwargs):
        if "ok.who.int" in url:
            return "这是一段经过清洗的完整权威医学指南正文，包含详细的护理步骤、安全剂量说明与就医指征提醒。" * 3
        return None

    monkeypatch.setattr("kb_common.web_search.fetch_and_extract_page", _fake_fetch)
    items = [
        WebEvidenceItem(citation_id="W1", title="Guide", url="https://ok.who.int/a", domain="ok.who.int", snippet="短摘要1"),
        WebEvidenceItem(citation_id="W2", title="Blocked", url="https://fail.who.int/b", domain="fail.who.int", snippet="短摘要2"),
    ]
    cfg = WebSearchConfig(enabled=True, fetch_page_snippet=True, fetch_timeout_seconds=3.0, max_snippet_chars=1200)
    count = await enrich_items_with_page_content(items, cfg)
    assert count == 1
    assert items[0].fetched_full_text is True
    assert "权威医学指南正文" in items[0].snippet
    assert items[1].fetched_full_text is False
    assert items[1].snippet == "短摘要2"
