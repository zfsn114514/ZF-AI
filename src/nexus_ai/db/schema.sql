-- ZF AI 持久层 v1 基线结构（由 migrations.py 作为 1 号迁移执行）。
-- 全部时间戳为 ISO 8601 UTC 文本（含时区偏移 +00:00），字典序即时间序。
-- 布尔值以 INTEGER 0/1 存储，全部 SQL 由 repositories.py 参数化执行。

PRAGMA foreign_keys = ON;

-- 角色：软删除（is_deleted=1 后不进入 list/get，但数据保留）
CREATE TABLE characters (
    id           TEXT PRIMARY KEY,
    name         TEXT    NOT NULL,
    persona      TEXT    NOT NULL DEFAULT '',
    greeting     TEXT    NOT NULL DEFAULT '',
    tags_json    TEXT    NOT NULL DEFAULT '[]',
    avatar_color TEXT    NOT NULL DEFAULT '',
    avatar_path  TEXT    NOT NULL DEFAULT '',
    model_id     TEXT    NOT NULL DEFAULT '',
    voice_name   TEXT    NOT NULL DEFAULT '',
    voice_rate   INTEGER NOT NULL DEFAULT 0,
    voice_volume INTEGER NOT NULL DEFAULT 80,
    created_at   TEXT    NOT NULL,
    updated_at   TEXT    NOT NULL,
    is_deleted   INTEGER NOT NULL DEFAULT 0 CHECK (is_deleted IN (0, 1))
);

CREATE INDEX idx_characters_active ON characters (is_deleted, updated_at);

-- 聊天消息：按角色分页读取；角色被硬删时级联清理（软删不触发）
CREATE TABLE chat_messages (
    id            TEXT PRIMARY KEY,
    character_id  TEXT NOT NULL REFERENCES characters (id) ON DELETE CASCADE,
    role          TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system')),
    content       TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX idx_messages_by_character
    ON chat_messages (character_id, created_at, id);

-- 模型 Provider 配置（api_key 明文列由规格指定；调用方可自行传入占位引用）
CREATE TABLE providers (
    id            TEXT PRIMARY KEY,
    name          TEXT    NOT NULL,
    provider_type TEXT    NOT NULL DEFAULT 'openai_compatible',
    base_url      TEXT    NOT NULL DEFAULT '',
    api_key       TEXT    NOT NULL DEFAULT '',
    model_id      TEXT    NOT NULL DEFAULT '',
    enabled       INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1))
);

-- 键值设置
CREATE TABLE settings_kv (
    key       TEXT PRIMARY KEY,
    value_json TEXT NOT NULL
);

