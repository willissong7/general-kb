# 知识库系统文档中心

本目录按**版本/特性目录**管理各阶段文档，每个目录内部采用统一规范（`product/`、`architecture/`、`guides/`），遵循项目根目录 [AGENTS.md](../AGENTS.md) 与 [目录架构规范 (`ARCHITECTURE.md`)](./ARCHITECTURE.md)。

> **快捷入口**：
> - 查看当前最新系统架构图与全部设计文档索引 → **[当前系统设计总览 (`CURRENT_SYSTEM.md`)](./CURRENT_SYSTEM.md)**
> - 查阅知识库底层技术原理与周边科普笔记 → **[技术原理与科普 (`concepts/README.md`)](./concepts/README.md)**

---

## 1. 最新特性演进：`feat-admin-hot-config`（可视化热配置、浅色管理台、Icon 存库与双源联网检索）

- **产品与需求 (`product/`)**：
  - [需求规格说明书 (`requirements.md`)](./feat-admin-hot-config/product/requirements.md) — 配置体系精简与 `/admin` 热配置、浅色系重构、系统 Icon 上传存库、SearXNG + 1 跳网页正文抓取双源检索需求
- **系统架构 (`architecture/`)**：
  - [详细架构设计 (`design.md`)](./feat-admin-hot-config/architecture/design.md) — 极简 `.env` + `app_config.db` 双端热同步、浅色 `/admin`、LangGraph 双源并行检索 Sub-Agent 与 1 跳安全正文清洗设计
  - [实施任务清单 (`tasks.md`)](./feat-admin-hot-config/architecture/tasks.md) — Stage 1 ~ Stage 6 全量任务拆分与验收记录

---

## 2. 通用底座主干：`feat-general-kb-v2`（v2.0 通用知识库底座）

- **产品与界面 (`product/`)**：
  - [需求规格说明书 (`requirements.md`)](./feat-general-kb-v2/product/requirements.md) — 通用化、单实例单领域与多用户需求
  - [双端 UI/UX 设计规范 (`ui_design.md`)](./feat-general-kb-v2/product/ui_design.md) — 双端配置驱动 UI/UX 规范
- **系统架构 (`architecture/`)**：
  - [系统总体架构与详细设计 (`system_design.md`)](./feat-general-kb-v2/architecture/system_design.md) — 4 核心容器 + 2 独立公用服务、混合检索、7 节点双源智能体、独立认证与三 SQLite 架构
  - [领域解耦与配置架构设计 (`design.md`)](./feat-general-kb-v2/architecture/design.md) — Qdrant `payload_schema` SSOT、自定义标签器、安全护栏与 SPI 插件契约
  - [实施任务清单 (`tasks.md`)](./feat-general-kb-v2/architecture/tasks.md) — Stage 1 ~ Stage 4 全量实施与验收清单
- **部署与使用指南 (`guides/`)**：
  - [跨平台部署与运维手册 (`deployment.md`)](./feat-general-kb-v2/guides/deployment.md) — 一键部署、4+2 服务拓扑、离线模型拉取与排障
  - [产品使用与多端 MCP 接入指南 (`user_guide.md`)](./feat-general-kb-v2/guides/user_guide.md) — `/chat`、`/admin` 热配置教程及多端 MCP 接入
- **参考示例 (`examples/`)**：
  - [菜谱领域参考配置 (`examples/cooking/`)](./feat-general-kb-v2/examples/cooking/system.yaml)
- **数据库初始化脚本与独立 SQL**：[scripts/init_db.py](../scripts/init_db.py)（执行 `sql/ddl/*.sql` 与 `sql/dml/*.sql`）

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
