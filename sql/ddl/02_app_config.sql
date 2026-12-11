-- =============================================================================
-- General-KB 业务热配置库建表脚本 (data/server/app_config.db)
-- =============================================================================
PRAGMA journal_mode = WAL;

-- 内置场景预设模板表（只读种子库：首次初始化或后台切换预设时从此表复制一份到 app_config_state）
CREATE TABLE IF NOT EXISTS app_config_presets (
    id              TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    description     TEXT NOT NULL DEFAULT '',
    config_json     TEXT NOT NULL,
    jieba_dict_text TEXT NOT NULL DEFAULT ''
);

-- 当前系统正式生效配置（id 固定为 1；所有运行期修改仅更新此表，不改动预设模板表）
CREATE TABLE IF NOT EXISTS app_config_state (
    id              INTEGER PRIMARY KEY CHECK (id = 1),
    version         INTEGER NOT NULL DEFAULT 1,
    config_json     TEXT    NOT NULL,
    jieba_dict_text TEXT    NOT NULL DEFAULT '',
    updated_by      TEXT    NOT NULL DEFAULT 'system_seed',
    updated_at      TEXT    NOT NULL
);

-- 历史版本快照表（支持最近 20 版一键回滚）
CREATE TABLE IF NOT EXISTS app_config_history (
    version         INTEGER PRIMARY KEY,
    config_json     TEXT    NOT NULL,
    jieba_dict_text TEXT    NOT NULL DEFAULT '',
    change_summary  TEXT    NOT NULL DEFAULT '',
    updated_by      TEXT    NOT NULL DEFAULT 'admin',
    created_at      TEXT    NOT NULL
);

-- 系统媒体资产表（图标等大体积资产独立单行存储，全局仅 1 份，绝不随配置历史重复拷贝）
CREATE TABLE IF NOT EXISTS app_system_assets (
    asset_key   TEXT PRIMARY KEY,
    data_uri    TEXT NOT NULL DEFAULT '',
    updated_by  TEXT NOT NULL DEFAULT 'system_seed',
    updated_at  TEXT NOT NULL
);
