# 自定义元数据提取插件目录 (`plugins/kb_ingest/extractors/`)

本目录用于存放实现 [BaseMetadataExtractor](../../../src/kb_common/interfaces.py) SPI 契约的自定义元数据提取插件，与业务源码 `src/` 彻底解耦。

> **当前状态**：常规场景建议直接使用 `/admin` → **系统热配置 → 自定义元数据标签器（正则）**；本目录为二期复杂逻辑提取（如外部规则库、多字段联合计算、NLP 实体识别）预留的 SPI 扩展点，已提供完整参考实现 [example_extractor.py.example](./example_extractor.py.example)。

## 编写规范

1. 复制 [example_extractor.py.example](./example_extractor.py.example) 为 `<your_name>.py`（`.example` 后缀默认不会被自动扫描加载）。
2. 继承 `kb_common.interfaces.BaseMetadataExtractor` 并实现 `extract(self, chunk_ctx: dict[str, Any]) -> dict[str, Any]`。
3. **`chunk_ctx` 可用字段**：`text`、`parent_text`、`chapter`、`source`、`page`、`chunk_index`、`doc_meta`。
4. **返回值与自动建索引映射**：
   - `str` / `list[str]` → Qdrant `KEYWORD` 索引
   - `bool` → Qdrant `BOOL` 索引
   - `int` → Qdrant `INTEGER` 索引
   - `float` → Qdrant `FLOAT` 索引
   - 值为 `None` 的键自动忽略；禁止覆盖系统保留字段（`doc_id`、`node_id`、`parent_id`、`parent_text`、`source`、`file_name`、`doc_type`、`chapter_path`、`page_number`、`is_table`、`created_at`）。
