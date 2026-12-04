# 知识库技术原理与周边科普 (`docs/concepts/`)

> 本目录专门沉淀围绕本地知识库、RAG 检索、向量数据库、分词算法、重排模型、智能体编排与 MCP 协议等方向的**原理性讲解文档**，用于随问随记、系统化理解底层机制。

---

## 目录索引

| 序号 | 专题文档 | 涵盖核心问题 | 更新时间 |
| :---: | :--- | :--- | :---: |
| 1 | [向量化前的文档切分：核心问题与工程解法 (`document_chunking.md`)](./document_chunking.md) | 切分粒度、父子分块、上下文断裂、中文边界、重叠度陷阱、表格保护、语义切分避坑、幂等去重与排障 | 2026-12-01 |
| 2 | [生产环境 LLM 网关架构与职责边界 (`llm_gateway_architecture.md`)](./llm_gateway_architecture.md) | 生产为何需要 AI Gateway、平台侧 vs 接入方归属、P0/P1 常用功能清单与无状态边界红线、开源选型与 `general-kb` 接入规范 | 2026-12-02 |
| 3 | [企业生产级 RAG 与智能体全生态全景解析（概念演进版） (`production_rag_ecosystem.md`)](./production_rag_ecosystem.md) | 5 大架构域职责边界（含双轨智能体编排、MaaS 运营控制台 Dashboard、基础设施归底）、技术选型中立参考架构图、本地 `general-kb` 对照表与 3 条核心铁律 | 2026-12-04 |

---

## 编写约定

- **文件命名**：小写英文 `snake_case.md`（如 `hybrid_search_and_bm25.md`、`jieba_sparse_vector.md`、`parent_child_chunking.md`）。
- **内容风格**：先讲直觉与生活类比，再落到本项目真实源码与数据流，必要时附 Mermaid 流程图，避免空洞术语堆砌。
- **同步索引**：每新增一篇原理文档，同步登记至本页目录表。
