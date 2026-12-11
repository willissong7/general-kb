# 当前系统设计总览（最新现行版本索引）

> **当前活跃版本**：`v2.0`（`feat-general-kb-v2` 通用底座 + `feat-admin-hot-config` 浅色热配置台、Icon 存库、公用 LLM/SearXNG 解耦与双源 1 跳正文检索）  
> 本文件仅作为**当前最新系统设计的快捷入口**，不重复撰写正文内容；所有详细设计均指向权威专题文档。

---

## 全景架构图

![General-KB 全本地通用知识库与智能体全景架构](./feat-general-kb-v2/architecture/images/system_architecture.svg)

---

## 最新权威文档直达

| 文档分类 | 文档名称 | 说明 |
| :--- | :--- | :--- |
| **系统总体架构** | [系统总体架构与详细设计 (`system_design.md`)](./feat-general-kb-v2/architecture/system_design.md) | 4 核心容器 + 2 独立公用服务、混合检索、7 节点双源智能体、独立认证与三 SQLite 架构 |
| **热配置与双源检索** | [热配置与双源检索架构设计 (`feat-admin-hot-config/design.md`)](./feat-admin-hot-config/architecture/design.md) | `app_config.db` 20 版回滚、浅色 `/admin` 7 分组热配置、Base64 Icon、SearXNG + 1 跳网页正文抓取 |
| **热配置需求与任务** | [需求文档 (`requirements.md`)](./feat-admin-hot-config/product/requirements.md) · [任务清单 (`tasks.md`)](./feat-admin-hot-config/architecture/tasks.md) | Stage 1 ~ Stage 6 需求与全量验收记录 |
| **领域解耦设计** | [领域解耦与配置架构设计 (`design.md`)](./feat-general-kb-v2/architecture/design.md) | Qdrant `payload_schema` SSOT、自定义标签器、声明式护栏与 SPI 预留 |
| **数据库 DDL / DML 初始化** | [独立 SQL 目录 (`sql/`)](../sql/ddl/02_app_config.sql) · [初始化脚本 (`scripts/init_db.py`)](../scripts/init_db.py) | 独立建表 DDL 与幂等种子 DML，由 `start.bat` 与容器启动自动执行（零 YAML 配置文件） |
| **产品需求与规范** | [v2.0 需求规格 (`requirements.md`)](./feat-general-kb-v2/product/requirements.md) · [UI/UX 规范 (`ui_design.md`)](./feat-general-kb-v2/product/ui_design.md) | 通用化功能规格与双端浅色 UI/UX 规范 |
| **部署运维** | [跨平台部署与运维手册 (`deployment.md`)](./feat-general-kb-v2/guides/deployment.md) | 4+2 服务部署、模型选型、WSL2 显存与 SearXNG 排障 |
| **使用与接入** | [产品使用与多端 MCP 接入指南 (`user_guide.md`)](./feat-general-kb-v2/guides/user_guide.md) | 双端操作教程、`/admin` 热配置与多端 MCP 接入配置 |
| **跨领域示例** | [菜谱领域参考配置 (`examples/cooking/`)](./feat-general-kb-v2/examples/cooking/system.yaml) | 非育儿行业零代码配置参考 |
| **外部网关接入协议** | [外部统一网关认证与反代协议 (`feat-gateway-auth/design.md`)](./feat-gateway-auth/architecture/design.md) | 网关无关 Forward-Auth 身份头协议、`AUTH_MODE=local\|gateway`、子路径自适应与防伪设计 |
| **概念与企业级演进** | [生产级 RAG 概念知识库 (`concepts/README.md`)](./concepts/README.md) | 工业级 RAG 生态全景架构、LLM 网关与文档分块原理 |
