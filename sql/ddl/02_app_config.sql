-- =============================================================================
-- General-KB 业务热配置库建表脚本 (data/server/app_config.db)
-- =============================================================================
PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS app_config_state (
    id              INTEGER PRIMARY KEY CHECK (id = 1),
    version         INTEGER NOT NULL DEFAULT 1,
    config_json     TEXT    NOT NULL,
    jieba_dict_text TEXT    NOT NULL DEFAULT '',
    updated_by      TEXT    NOT NULL DEFAULT 'system_seed',
    updated_at      TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS app_config_history (
    version         INTEGER PRIMARY KEY,
    config_json     TEXT    NOT NULL,
    jieba_dict_text TEXT    NOT NULL DEFAULT '',
    change_summary  TEXT    NOT NULL DEFAULT '',
    updated_by      TEXT    NOT NULL DEFAULT 'admin',
    created_at      TEXT    NOT NULL
);
