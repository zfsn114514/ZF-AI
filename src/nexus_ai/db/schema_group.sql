-- 群聊：一个群 = 两个及以上 AI 角色 + 用户，消息按群隔离存放。
-- 纯追加结构（新表 + 新索引），对既有单角色对话数据零影响。
-- 时间戳同样是 ISO 8601 UTC 文本，字典序即时间序。

CREATE TABLE IF NOT EXISTS chat_groups (
    id               TEXT PRIMARY KEY,
    name             TEXT NOT NULL,
    avatar_color     TEXT NOT NULL DEFAULT '',
    member_ids_json  TEXT NOT NULL DEFAULT '[]',
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_chat_groups_updated ON chat_groups (updated_at);

-- 群消息：speaker_* 记录这条 AI 发言属于哪个成员；用户消息留空。
CREATE TABLE IF NOT EXISTS chat_group_messages (
    id            TEXT PRIMARY KEY,
    group_id      TEXT NOT NULL REFERENCES chat_groups (id) ON DELETE CASCADE,
    role          TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system')),
    speaker_id    TEXT NOT NULL DEFAULT '',
    speaker_name  TEXT NOT NULL DEFAULT '',
    content       TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_group_messages
    ON chat_group_messages (group_id, created_at, id);
