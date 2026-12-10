# 知识库系统文档中心

本目录按**版本/分支目录**管理各里程碑文档，每个版本目录内部采用统一规范（`product/`、`architecture/`、`guides/`），遵循项目根目录 [AGENTS.md](../AGENTS.md) 与 [目录架构规范 (`ARCHITECTURE.md`)](./ARCHITECTURE.md)。

> **快捷入口**：
> - 查看当前最新系统架构图与全部设计文档索引 → **[当前系统设计总览 (`CURRENT_SYSTEM.md`)](./CURRENT_SYSTEM.md)**
> - 查阅知识库底层技术原理与周边科普笔记 → **[技术原理与科普 (`concepts/README.md`)](./concepts/README.md)**

---

## 1. 规划中演进版本：`feat-admin-hot-config`（v2.1 可视化热配置、浅色管理台与双源联网检索）

- **产品与需求 (`product/`)**：
  - [需求规格说明书 (`requirements.md`)](./feat-admin-hot-config/product/requirements.md) — 配置体系精简与 `/admin` 热配置、`/admin` 浅色系重构、本地知识库 + 外部权威专业网站双源并行检索需求
- **系统架构 (`architecture/`)**：
  - [详细架构设计 (`design.md`)](./feat-admin-hot-config/architecture/design.md) — 极简 `.env` + SQLite 配置库 + 双端热同步、`/admin` 浅色视觉 Token、LangGraph 双源并行检索 Sub-Agent 与白名单熔断设计
  - [实施任务清单 (`tasks.md`)](./feat-admin-hot-config/architecture/tasks.md) — Stage 1 ~ Stage 5 全量任务拆分与验收清单

---

## 2. 当前运行版本：`feat-general-kb-v2`（v2.0 通用知识库底座）

- **产品与界面 (`product/`)**：
  - [需求规格说明书 (`requirements.md`)](./feat-general-kb-v2/product/requirements.md) — 通用化、单实例单领域与按组件配置需求
  - [双端 UI/UX 设计规范 (`ui_design.md`)](./feat-general-kb-v2/product/ui_design.md) — 配置驱动 `/admin` 暗色控制台与 `/chat` 浅色对话台
- **系统架构 (`architecture/`)**：
  - [系统总体架构与详细设计 (`system_design.md`)](./feat-general-kb-v2/architecture/system_design.md) — v2.0 全景架构图、5 容器运行机制、独立认证子包 `kb_server/auth`、开放 Payload 与双 SQLite 架构
  - [领域解耦与配置契约设计方案 (`design.md`)](./feat-general-kb-v2/architecture/design.md) — 三份组件配置（`system.yaml` / `kb_server.yaml` / `kb_agent.yaml`）、Qdrant `payload_schema` SSOT、安全护栏与 SPI 插件契约
  - [实施任务清单 (`tasks.md`)](./feat-general-kb-v2/architecture/tasks.md) — Stage 1 ~ Stage 4 全量实施与验收清单
- **部署与使用指南 (`guides/`)**：
  - [跨平台部署与运维手册 (`deployment.md`)](./feat-general-kb-v2/guides/deployment.md) — 一键部署、`config/` 只读挂载与热重启、离线模型拉取与排障
  - [产品使用与多端 MCP 接入指南 (`user_guide.md`)](./feat-general-kb-v2/guides/user_guide.md) — `/chat`、`/admin` 教程及多端 MCP（`get_kb_schema` / 动态检索工具）接入
- **参考示例 (`examples/`)**：
  - [菜谱领域参考配置 (`examples/cooking/`)](./feat-general-kb-v2/examples/cooking/system.yaml)
- **配置目录说明**：[config/README.md](../config/README.md)

---

## 3. 历史基线版本：`parenting-kb-v1`（v1.0.0 育儿专用版归档）

- **产品与界面 (`product/`)**：
  - [需求规格说明书 (`requirements.md`)](./parenting-kb-v1/product/requirements.md)
  - [双端 UI/UX 设计规范 (`ui_design.md`)](./parenting-kb-v1/product/ui_design.md)
- **系统架构 (`architecture/`)**：
  - [系统总体架构与详细设计 (`system_design.md`)](./parenting-kb-v1/architecture/system_design.md)（含 v1.0.0 全景架构图）
- **部署与使用指南 (`guides/`)**：
  - [跨平台部署与运维手册 (`deployment.md`)](./parenting-kb-v1/guides/deployment.md)
  - [产品使用与多端 MCP 接入指南 (`user_guide.md`)](./parenting-kb-v1/guides/user_guide.md)
