-- ZF AI 持久层 v4：角色生活（日记 / 虚拟时钟 / 生活事件流）
-- 由 migrations.py 作为 4 号迁移执行。只增不改：v1/v2/v3 已发布。
--
-- 设计要点
-- --------
-- * journals：角色日记。entry_date 是"角色本地日"（YYYY-MM-DD），
--   与 UTC 时间戳分开存放——角色所在时区决定"今天"是哪一天，
--   而记录落库时刻仍用 UTC。source 区分自动生成与手动添加；
--   is_deleted 软删除（日记被删后仍保留行，便于回溯与撤销）。
-- * sim_clock：每个角色一台虚拟时钟，关闭软件后按真实时间差补算
--   （ADR-05）。speed > 0 表示虚拟时间相对真实时间的流速。
-- * sim_events：角色在虚拟时间里"做过什么"。at 是虚拟时间，
--   created_at 是落库的真实时刻——两者不可混用。

PRAGMA foreign_keys = ON;

CREATE TABLE journals (
    id           TEXT PRIMARY KEY,
    character_id TEXT NOT NULL REFERENCES characters (id) ON DELETE CASCADE,
    entry_date   TEXT NOT NULL,              -- 'YYYY-MM-DD'（角色本地日）
    content      TEXT NOT NULL,
    mood         TEXT NOT NULL DEFAULT '',
    source       TEXT NOT NULL DEFAULT 'auto' CHECK (source IN ('auto', 'manual')),
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    is_deleted   INTEGER NOT NULL DEFAULT 0 CHECK (is_deleted IN (0, 1))
);

CREATE INDEX idx_journal_char_date ON journals (character_id, entry_date DESC);

CREATE TABLE sim_clock (
    character_id   TEXT PRIMARY KEY REFERENCES characters (id) ON DELETE CASCADE,
    virtual_now    TEXT NOT NULL,      -- ISO8601 UTC，角色的"当下"
    last_real_time TEXT NOT NULL,      -- 上次推进的真实时刻
    speed          REAL NOT NULL DEFAULT 1.0 CHECK (speed > 0),
    updated_at     TEXT NOT NULL
);

CREATE TABLE sim_events (
    id           TEXT PRIMARY KEY,
    character_id TEXT NOT NULL REFERENCES characters (id) ON DELETE CASCADE,
    at           TEXT NOT NULL,        -- 虚拟时间
    kind         TEXT NOT NULL DEFAULT 'activity',
    summary      TEXT NOT NULL,
    created_at   TEXT NOT NULL
);

CREATE INDEX idx_sim_event_char ON sim_events (character_id, at DESC);

