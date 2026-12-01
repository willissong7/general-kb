# 当前系统设计总览（最新现行版本索引）

> **当前活跃版本**：`feat-general-kb-v2`（通用本地知识库与智能体系统 v2.0）  
> 本文件仅作为**当前最新系统设计的快捷入口**，不重复撰写正文内容；所有详细设计均指向最新分支版本目录下的权威文档。

---

## 全景架构图

![General-KB (v2.0) 通用底座与领域配置解耦运行机制全景架构](./feat-general-kb-v2/architecture/images/system_architecture.svg)

---

## 最新权威文档直达

| 文档分类 | 文档名称 | 说明 |
| :--- | :--- | :--- |
| **系统架构** | [系统总体架构与详细设计 (`system_design.md`)](./feat-general-kb-v2/architecture/system_design.md) | 5 容器运行机制、混合检索、7 节点智能体、独立认证子包与双 SQLite 架构 |
| **领域解耦设计** | [领域解耦与配置契约设计方案 (`design.md`)](./feat-general-kb-v2/architecture/design.md) | 三份组件配置契约、Qdrant `payload_schema` SSOT、护栏运行机制与 SPI 预留 |
| **实施清单** | [分阶段实施任务清单 (`tasks.md`)](./feat-general-kb-v2/architecture/tasks.md) | Stage 1 ~ Stage 4 全量任务与验收状态 |
| **配置手册** | [配置文件说明手册 (`config/README.md`)](../config/README.md) | `system.yaml` / `kb_server.yaml` / `kb_agent.yaml` / `jieba_dict.txt` 用途与优先级 |
| **产品需求** | [需求规格说明书 (`requirements.md`)](./feat-general-kb-v2/product/requirements.md) | 通用化功能与非功能需求规格 |
| **界面规范** | [双端 UI/UX 设计规范 (`ui_design.md`)](./feat-general-kb-v2/product/ui_design.md) | `/admin` 暗色控制台与 `/chat` 浅色问答台配置驱动规范 |
| **部署运维** | [跨平台部署与运维手册 (`deployment.md`)](./feat-general-kb-v2/guides/deployment.md) | 一键部署、配置热重启、离线模型与排障 |
| **使用与接入** | [产品使用与多端 MCP 接入指南 (`user_guide.md`)](./feat-general-kb-v2/guides/user_guide.md) | 双端操作教程及多端 MCP 接入配置 |
| **跨领域示例** | [菜谱领域参考配置 (`examples/cooking/`)](./feat-general-kb-v2/examples/cooking/system.yaml) | 非育儿行业零代码配置参考 |
