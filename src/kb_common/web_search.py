"""Pluggable authoritative web search module with domain allowlist, SSRF guard, and timeout circuit breaker."""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import time
from typing import Any, Literal
from urllib.parse import parse_qs, unquote, urlparse

from bs4 import BeautifulSoup
import httpx
from pydantic import BaseModel, Field

from kb_common.app_config import WebSearchConfig

logger = logging.getLogger("kb_common.web_search")

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)


class WebEvidenceItem(BaseModel):
    """Single cleaned web search evidence item with traceable URL."""

    source_type: Literal["web"] = "web"
    citation_id: str = ""
    title: str
    url: str
    domain: str
    snippet: str
    fetched_full_text: bool = False
    published_date: str = ""


class WebSearchResult(BaseModel):
    """Result envelope returned by search_web_sources (never raises on network errors)."""

    ok: bool = True
    status: Literal["ok", "disabled", "degraded", "timeout"] = "ok"
    provider: str = "duckduckgo"
    latency_ms: int = 0
    items: list[WebEvidenceItem] = Field(default_factory=list)
    note: str = ""


def _extract_domain(url: str) -> str:
    try:
        host = (urlparse(url).hostname or "").lower().strip(".")
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return ""


def is_safe_public_url(url: str) -> bool:
    """Reject non-HTTP(S) schemes and private/loopback/link-local IP addresses (SSRF guard)."""
    try:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return False
        host = (parsed.hostname or "").lower().strip(".")
        if not host or host in ("localhost", "host.docker.internal"):
            return False
        try:
            ip = ipaddress.ip_address(host)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return False
        except ValueError:
            # Domain name (not raw IP); block obvious internal suffixes
            if host.endswith(".local") or host.endswith(".internal"):
                return False
        return True
    except Exception:
        return False


def domain_matches_allowlist(url: str, allowed_domains: list[str]) -> bool:
    """Check whether URL's hostname matches any allowed domain (exact or subdomain)."""
    if not allowed_domains:
        return True
    host = _extract_domain(url)
    if not host:
        return False
    for raw_dom in allowed_domains:
        dom = raw_dom.lower().strip(".")
        if dom.startswith("www."):
            dom = dom[4:]
        if host == dom or host.endswith(f".{dom}"):
            return True
    return False


def _build_domain_scoped_query(query: str, cfg: WebSearchConfig) -> str:
    """Append site: filter when domain allowlist is configured in strict mode."""
    cleaned = query.strip()
    if cfg.allowed_domains and cfg.domain_mode == "strict":
        # Limit site clauses to 6 domains to stay within search engine query limits
        clauses = " OR ".join(f"site:{d}" for d in cfg.allowed_domains[:6])
        return f"({clauses}) {cleaned}"
    return cleaned


def _post_filter_items(
    raw_items: list[WebEvidenceItem],
    cfg: WebSearchConfig,
) -> list[WebEvidenceItem]:
    """Enforce SSRF check, domain allowlist policy, deduplication, and citation numbering."""
    seen_urls: set[str] = set()
    preferred: list[WebEvidenceItem] = []
    others: list[WebEvidenceItem] = []

    for item in raw_items:
        url = (item.url or "").strip()
        if not url or url in seen_urls or not is_safe_public_url(url):
            continue
        seen_urls.add(url)
        item.domain = _extract_domain(url)
        item.snippet = re.sub(r"\s+", " ", (item.snippet or "").strip())[:400]
        item.title = re.sub(r"\s+", " ", (item.title or "").strip())[:160] or item.domain

        matched = domain_matches_allowlist(url, cfg.allowed_domains)
        if cfg.allowed_domains and cfg.domain_mode == "strict" and not matched:
            continue
        if matched:
            preferred.append(item)
        else:
            others.append(item)

    merged = (preferred + others)[: cfg.max_results]
    for idx, item in enumerate(merged, start=1):
        item.citation_id = f"W{idx}"
    return merged


async def _search_duckduckgo(query: str, cfg: WebSearchConfig) -> list[WebEvidenceItem]:
    scoped = _build_domain_scoped_query(query, cfg)
    async with httpx.AsyncClient(
        timeout=cfg.timeout_seconds,
        follow_redirects=True,
        headers={"User-Agent": _USER_AGENT},
    ) as client:
        resp = await client.post(
            "https://html.duckduckgo.com/html/",
            data={"q": scoped, "kl": "cn-zh"},
        )
        resp.raise_for_status()

    soup = BeautifulSoup(resp.text, "html.parser")
    items: list[WebEvidenceItem] = []
    for block in soup.select(".result"):
        link = block.select_one("a.result__a")
        if not link:
            continue
        href = (link.get("href") or "").strip()
        if "uddg=" in href:
            qs = parse_qs(urlparse(href).query)
            if "uddg" in qs and qs["uddg"]:
                href = unquote(qs["uddg"][0])
        title = link.get_text(" ", strip=True)
        snip_el = block.select_one(".result__snippet")
        snippet = snip_el.get_text(" ", strip=True) if snip_el else ""
        if href and title:
            items.append(
                WebEvidenceItem(
                    title=title,
                    url=href,
                    domain=_extract_domain(href),
                    snippet=snippet,
                )
            )
    return items


async def _search_tavily(query: str, cfg: WebSearchConfig) -> list[WebEvidenceItem]:
    if not cfg.api_key:
        raise ValueError("Tavily 搜索引擎未配置 API Key")
    payload: dict[str, Any] = {
        "api_key": cfg.api_key,
        "query": query,
        "max_results": min(cfg.max_results * 2, 10),
        "search_depth": "basic",
        "include_answer": False,
    }
    if cfg.allowed_domains and cfg.domain_mode == "strict":
        payload["include_domains"] = cfg.allowed_domains
    endpoint = cfg.endpoint_url.strip() or "https://api.tavily.com/search"
    async with httpx.AsyncClient(timeout=cfg.timeout_seconds) as client:
        resp = await client.post(endpoint, json=payload)
        resp.raise_for_status()
        data = resp.json()
    return [
        WebEvidenceItem(
            title=r.get("title", ""),
            url=r.get("url", ""),
            domain=_extract_domain(r.get("url", "")),
            snippet=r.get("content", ""),
            published_date=r.get("published_date", "") or "",
        )
        for r in data.get("results", [])
    ]


async def _search_serper(query: str, cfg: WebSearchConfig) -> list[WebEvidenceItem]:
    if not cfg.api_key:
        raise ValueError("Serper 搜索引擎未配置 API Key")
    scoped = _build_domain_scoped_query(query, cfg)
    endpoint = cfg.endpoint_url.strip() or "https://google.serper.dev/search"
    async with httpx.AsyncClient(timeout=cfg.timeout_seconds) as client:
        resp = await client.post(
            endpoint,
            headers={"X-API-KEY": cfg.api_key, "Content-Type": "application/json"},
            json={"q": scoped, "num": min(cfg.max_results * 2, 10), "hl": "zh-cn"},
        )
        resp.raise_for_status()
        data = resp.json()
    return [
        WebEvidenceItem(
            title=r.get("title", ""),
            url=r.get("link", ""),
            domain=_extract_domain(r.get("link", "")),
            snippet=r.get("snippet", ""),
            published_date=r.get("date", "") or "",
        )
        for r in data.get("organic", [])
    ]


async def _search_bocha(query: str, cfg: WebSearchConfig) -> list[WebEvidenceItem]:
    if not cfg.api_key:
        raise ValueError("Bocha 博查搜索引擎未配置 API Key")
    scoped = _build_domain_scoped_query(query, cfg)
    endpoint = cfg.endpoint_url.strip() or "https://api.bochaai.com/v1/web-search"
    async with httpx.AsyncClient(timeout=cfg.timeout_seconds) as client:
        resp = await client.post(
            endpoint,
            headers={"Authorization": f"Bearer {cfg.api_key}", "Content-Type": "application/json"},
            json={"query": scoped, "summary": True, "count": min(cfg.max_results * 2, 10)},
        )
        resp.raise_for_status()
        data = resp.json()
    web_pages = (data.get("data") or {}).get("webPages", {}).get("value", [])
    return [
        WebEvidenceItem(
            title=r.get("name", ""),
            url=r.get("url", ""),
            domain=_extract_domain(r.get("url", "")),
            snippet=r.get("summary") or r.get("snippet", ""),
            published_date=r.get("datePublished", "") or "",
        )
        for r in web_pages
    ]


async def _search_searxng(query: str, cfg: WebSearchConfig) -> list[WebEvidenceItem]:
    endpoint = cfg.endpoint_url.strip().rstrip("/")
    if not endpoint:
        raise ValueError("SearXNG 未配置 endpoint_url（例如 http://searxng:8080）")
    scoped = _build_domain_scoped_query(query, cfg)
    async with httpx.AsyncClient(timeout=cfg.timeout_seconds) as client:
        resp = await client.get(
            f"{endpoint}/search",
            params={"q": scoped, "format": "json", "language": "zh-CN"},
        )
        resp.raise_for_status()
        data = resp.json()
    return [
        WebEvidenceItem(
            title=r.get("title", ""),
            url=r.get("url", ""),
            domain=_extract_domain(r.get("url", "")),
            snippet=r.get("content", ""),
            published_date=r.get("publishedDate", "") or "",
        )
        for r in data.get("results", [])
    ]


_PROVIDERS = {
    "duckduckgo": _search_duckduckgo,
    "tavily": _search_tavily,
    "serper": _search_serper,
    "bocha": _search_bocha,
    "searxng": _search_searxng,
}


_MAX_FETCH_BYTES = 2 * 1024 * 1024  # 2 MB hard cap for 1-hop page fetch
_MIN_EXTRACTED_CHARS = 120          # Fallback to search snippet if page is JS-only/empty
_NOISE_TAGS = (
    "script",
    "style",
    "noscript",
    "nav",
    "header",
    "footer",
    "aside",
    "form",
    "iframe",
    "svg",
    "button",
)


def extract_clean_text_from_html(html: str, max_chars: int = 1500) -> str:
    """Strip boilerplate tags and extract main article text cleanly from raw HTML."""
    if not html or not html.strip():
        return ""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.find_all(_NOISE_TAGS):
        tag.decompose()

    root = (
        soup.find("article")
        or soup.find("main")
        or soup.find(attrs={"role": "main"})
        or soup.body
        or soup
    )

    blocks: list[str] = []
    for el in root.find_all(["h1", "h2", "h3", "h4", "p", "li"]):
        txt = re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()
        min_len = 4 if el.name in ("h1", "h2", "h3", "h4") else 12
        if len(txt) >= min_len:
            blocks.append(txt)

    if blocks:
        combined = "\n".join(blocks)
    else:
        combined = re.sub(r"\s+", " ", root.get_text(" ", strip=True)).strip()

    if len(combined) > max_chars:
        combined = combined[: max_chars - 1].rstrip() + "…"
    return combined


async def fetch_and_extract_page(
    url: str,
    *,
    timeout_seconds: float = 4.0,
    max_chars: int = 1500,
) -> str | None:
    """1-hop safe HTML fetch with SSRF redirect check, 2MB cap, and silent fallback on failure."""
    if not is_safe_public_url(url):
        return None
    try:
        async with httpx.AsyncClient(
            timeout=timeout_seconds,
            follow_redirects=True,
            max_redirects=4,
            headers={"User-Agent": _USER_AGENT, "Accept": "text/html,text/plain;q=0.9,*/*;q=0.1"},
        ) as client:
            async with client.stream("GET", url) as resp:
                if resp.status_code != 200:
                    return None
                # Re-verify final URL after any redirects (prevents 302 -> 127.0.0.1 SSRF)
                if not is_safe_public_url(str(resp.url)):
                    logger.warning("Blocked SSRF redirect target: %s", resp.url)
                    return None
                ctype = (resp.headers.get("content-type") or "").lower()
                if ctype and ("text/html" not in ctype and "text/plain" not in ctype and "application/xhtml" not in ctype):
                    return None

                chunks: list[bytes] = []
                total = 0
                async for chunk in resp.aiter_bytes():
                    total += len(chunk)
                    if total > _MAX_FETCH_BYTES:
                        break
                    chunks.append(chunk)

        raw_bytes = b"".join(chunks)
        if not raw_bytes:
            return None
        encoding = resp.encoding or "utf-8"
        html = raw_bytes.decode(encoding, errors="replace")
        cleaned = extract_clean_text_from_html(html, max_chars=max_chars)
        if len(cleaned) < _MIN_EXTRACTED_CHARS:
            return None
        return cleaned
    except Exception as exc:
        logger.debug("1-hop page fetch fallback for %s: %s", url, exc)
        return None


async def enrich_items_with_page_content(
    items: list[WebEvidenceItem],
    cfg: WebSearchConfig,
) -> int:
    """Concurrently fetch 1-hop full text for filtered Top-K items; returns count enriched."""
    if not items or not cfg.fetch_page_snippet:
        return 0

    async def _one(item: WebEvidenceItem) -> bool:
        text = await fetch_and_extract_page(
            item.url,
            timeout_seconds=cfg.fetch_timeout_seconds,
            max_chars=cfg.max_snippet_chars,
        )
        if text:
            item.snippet = text
            item.fetched_full_text = True
            return True
        return False

    results = await asyncio.gather(*(_one(it) for it in items), return_exceptions=True)
    return sum(1 for r in results if r is True)


async def search_web_sources(
    query: str,
    cfg: WebSearchConfig,
    *,
    force_enable: bool = False,
) -> WebSearchResult:
    """Execute Search + optional 1-hop Fetch pipeline with allowlist, SSRF guard, and timeout degradation."""
    if not force_enable and not cfg.enabled:
        return WebSearchResult(ok=True, status="disabled", provider=cfg.provider, note="网络检索未启用")

    cleaned_query = (query or "").strip()
    if not cleaned_query:
        return WebSearchResult(ok=True, status="ok", provider=cfg.provider, items=[])

    handler = _PROVIDERS.get(cfg.provider)
    if handler is None:
        return WebSearchResult(
            ok=False,
            status="degraded",
            provider=cfg.provider,
            note=f"不支持的搜索引擎: {cfg.provider}",
        )

    t0 = time.monotonic()
    try:
        raw_items = await asyncio.wait_for(
            handler(cleaned_query, cfg),
            timeout=cfg.timeout_seconds,
        )
        filtered = _post_filter_items(raw_items, cfg)
        enriched_count = 0
        if filtered and cfg.fetch_page_snippet:
            enriched_count = await enrich_items_with_page_content(filtered, cfg)
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        if not filtered:
            note = "未命中符合白名单条件的网页"
        elif cfg.fetch_page_snippet:
            note = f"召回 {len(filtered)} 条权威网页（{enriched_count} 条已提取正文）"
        else:
            note = f"召回 {len(filtered)} 条权威网页"
        return WebSearchResult(
            ok=True,
            status="ok",
            provider=cfg.provider,
            latency_ms=elapsed_ms,
            items=filtered,
            note=note,
        )
    except asyncio.TimeoutError:
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        logger.warning("Web search timed out after %dms (%s)", elapsed_ms, cfg.provider)
        return WebSearchResult(
            ok=False,
            status="timeout",
            provider=cfg.provider,
            latency_ms=elapsed_ms,
            note=f"网络检索超时（>{cfg.timeout_seconds:.0f}s），已自动降级为仅本地知识库作答",
        )
    except Exception as exc:
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        logger.warning("Web search degraded (%s): %s", cfg.provider, exc)
        return WebSearchResult(
            ok=False,
            status="degraded",
            provider=cfg.provider,
            latency_ms=elapsed_ms,
            note=f"网络检索暂不可用（{type(exc).__name__}），已自动降级为仅本地知识库作答",
        )
