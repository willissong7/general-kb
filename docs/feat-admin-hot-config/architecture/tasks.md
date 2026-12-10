# 实施任务拆分清单 (`tasks.md`)

> 对应需求：[requirements.md](../product/requirements.md) · 对应设计：[design.md](./design.md)  
> Stage 1 ~ Stage 6（含系统默认 Icon、Base64 存库上传、本地自建 SearXNG + 1 跳网页正文抓取）已全部完成上线并通过实测验收。

---

## Stage 1 ~ Stage 5：热配置内核、浅色管理台、双源基础与系统 Icon（✅ 已完成）

- [x] **Stage 1**：`UnifiedDynamicConfig`、`ConfigStore`（`app_config.db` + 20 版历史回滚 + YAML 自动 Seed）、3 套内置预设 + 单元测试
- [x] **Stage 2**：`kb-server` `ServerConfigRuntime` 热刷新、`jieba` 词典在线热重载、全套 `/api/admin/config/*` 接口
- [x] **Stage 3**：`web_search.py`（5 引擎 + 白名单 + SSRF + 超时降级）、`kb-agent` `RemoteConfigManager` 与 LangGraph 双源并行检索 + 单元测试
- [x] **Stage 4**：`/admin` 浅色系重构 + 7 分组配置台 + 系统默认 Icon 与 Base64 存库上传 + `/chat` 双源出处与 Favicon 渲染
- [x] **Stage 5**：精简 `.env.example` / `config/README.md` + 容器构建上线与实测验收

---

## Stage 6：本地自建 SearXNG 公用服务 + 1 跳目标网页正文抓取（✅ 已完成）

- [x] **6.1 搭建独立公用 SearXNG 目录**（`E:\Gitee\local-searxng-service\`）
  - 编写 `docker-compose.yml`（`searxng/searxng:latest`，容器名 `local_searxng_server`，映射 `8082:8080`）
  - 编写 `searxng/settings.yml`（开启 `formats: [html, json]`、关闭内网 `limiter`、配置中文与专业知识引擎：Bing / Baidu / Wikipedia / PubMed / GitHub 等）
  - 编写 `README.md`（启动与 `general-kb` 接入说明）
- [x] **6.2 扩展 `WebSearchConfig` 与 `WebEvidenceItem` 模型**（`src/kb_common/app_config.py`、`src/kb_common/web_search.py`）
  - 新增 `fetch_timeout_seconds`（默认 `4.0`）、`max_snippet_chars`（默认 `1500`），将 `fetch_page_snippet` 默认值调整为 `True`
  - `WebEvidenceItem` 新增 `fetched_full_text: bool = False`
- [x] **6.3 实现安全 1 跳网页正文并发抓取与清洗器**（`src/kb_common/web_search.py`）
  - 实现 `_fetch_and_extract_page(url, timeout, max_chars)`：流式读取 `≤ 2MB`、`Content-Type` 校验、重定向终点 SSRF 复检、去噪提取 `<article>`/`<main>` 核心正文
  - 对 Top-K 白名单结果并发 `asyncio.gather` 抓取，单页超时/403/JS 空壳自动静默回退为原短摘要
  - `search_web_sources()` 汇总标注正文抓取统计（如“召回 3 条权威网页（3 条已提取正文）”）
- [x] **6.4 `/admin` 网络数据源表单升级**（`src/kb_server/static/admin.html`）
  - 增加「抓取目标网页正文（1 跳清洗）」开关、单页抓取超时与正文字符上限输入框
  - 在「测试搜索效果」命中卡片中展示 `正文已提取 · N字` / `短摘要回退` 状态徽标
- [x] **6.5 单元测试与端到端实测验收**（`tests/test_web_search.py` + WSL2 容器实测）
  - 单元测试覆盖：正常 HTML 正文去噪提取、超大文件/非 HTML 拦截、重定向 SSRF 拦截、JS 空壳/超时静默回退原短摘要（`9/9` 通过）
  - 启动 `local_searxng_server`（`:8082`），容器内实测 `provider=searxng` + `http://host.docker.internal:8082` + 1 跳正文抓取端到端通过（3/3 命中并提取 1200 字干净正文，耗时 3.24s）
