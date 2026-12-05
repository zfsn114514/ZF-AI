-- ZF AI 持久层 v2：长期记忆（由 migrations.py 作为 2 号迁移执行）。
-- 只增不改：v1 的 schema.sql 已发布，禁止修改，新结构一律以追加迁移表达。
--
-- 设计要点
-- --------
-- * 记忆归属单一角色（character_id），天然隔离；不设跨角色共享表，
--   共享记忆属于后续版本，届时另加 memory_shares 关联表，不破坏本表。
-- * 软删除（is_deleted）：记忆被"遗忘"后仍保留行，便于回溯与撤销，
--   同时保证 character 的 ON DELETE CASCADE 仍是唯一硬删路径。
-- * importance 取 0.0-1.0 浮点，用于排序与注入预算裁剪。
-- * kind 限定枚举，便于 UI 分组与后续按类型设定不同衰减曲线。
-- * last_accessed_at 为后续"记忆衰减/复习"留出字段，当前仅写入不参与排序。

PRAGMA foreign_keys = ON;

CREATE TABLE memories (
    id               TEXT PRIMARY KEY,
    character_id     TEXT NOT NULL REFERENCES characters (id) ON DELETE CASCADE,
    content          TEXT NOT NULL,
    kind             TEXT NOT NULL DEFAULT 'fact'
                     CHECK (kind IN ('fact', 'preference', 'event', 'relationship')),
    importance       REAL NOT NULL DEFAULT 0.5
                     CHECK (importance >= 0.0 AND importance <= 1.0),
    source           TEXT NOT NULL DEFAULT 'manual'
                     CHECK (source IN ('manual', 'extracted', 'import')),
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    last_accessed_at TEXT NOT NULL DEFAULT '',
    is_deleted       INTEGER NOT NULL DEFAULT 0 CHECK (is_deleted IN (0, 1))
);

-- 主查询：某角色的全部有效记忆，按重要性倒序、创建时间倒序
CREATE INDEX idx_memories_by_character
    ON memories (character_id, is_deleted, importance DESC, created_at DESC);

-- 去重查询：按内容前缀定位同角色下的相似记忆
CREATE INDEX idx_memories_content
    ON memories (character_id, is_deleted, content);

