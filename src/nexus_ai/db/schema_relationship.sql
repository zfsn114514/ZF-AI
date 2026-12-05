-- ZF AI 持久层 v3：角色关系与模型绑定（由 migrations.py 作为 3 号迁移执行）。
-- 只增不改：v1（schema.sql）、v2（schema_memory.sql）已发布，禁止修改。
--
-- 设计要点
-- --------
-- * 关系是**有方向**的：A 对 B 的态度 ≠ B 对 A 的态度（ADR-04）。
--   因此主键用 id，方向由 (from_character_id, to_character_id) 表达，
--   并对该组合建唯一约束——同一方向只能有一条关系记录。
-- * to_character_id **故意不加外键**：它可以指向用户，约定用固定哨兵
--   id "__user__" 表示用户，不存在于 characters 表中。若加外键，
--   "角色 → 用户" 的关系将无法落库。from_character_id 才是真正的
--   角色，必须加外键并随角色硬删级联清理。
-- * affinity ∈ [-1, 1]：-1 厌恶 ~ 0 中立 ~ +1 亲密。
--   trust ∈ [0, 1]：0 完全不信任 ~ 1 绝对信任。
-- * stage 是关系阶段枚举，演进规则属业务层（Agent 03），持久层不判定。
-- * character_model_bindings：不同角色可绑定不同模型与参数（ADR-01）。
--   一个角色至多一条绑定记录，故以 character_id 为主键。
--
-- 与 core.models 的对齐
-- --------------------
-- core/models.py 是业务层唯一数据源，其 Relationship 带 interactions /
-- note、ModelBinding 带 source。这几个字段若不在表中，Agent 03 通过
-- 仓储写入时会被静默丢弃，因此本迁移**增量补齐**对应列（有默认值，
-- 不改变规格中已有列的语义）。命名差异（last_interaction vs
-- last_interaction_at）在 repositories.py 的别名映射表中收敛。

PRAGMA foreign_keys = ON;

CREATE TABLE relationships (
    id               TEXT PRIMARY KEY,
    from_character_id TEXT NOT NULL REFERENCES characters (id) ON DELETE CASCADE,
    -- 故意无外键：to_character_id 可为用户哨兵 "__user__"
    to_character_id   TEXT NOT NULL,
    affinity         REAL NOT NULL DEFAULT 0.0
                     CHECK (affinity >= -1.0 AND affinity <= 1.0),
    trust            REAL NOT NULL DEFAULT 0.5 CHECK (trust >= 0.0 AND trust <= 1.0),
    stage            TEXT NOT NULL DEFAULT 'stranger'
                     CHECK (stage IN ('stranger', 'acquaintance', 'friend', 'close', 'intimate')),
    last_interaction_at TEXT NOT NULL DEFAULT '',
    -- 与 core.models.Relationship 对齐的增量列
    interactions     INTEGER NOT NULL DEFAULT 0,
    note             TEXT NOT NULL DEFAULT '',
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    UNIQUE (from_character_id, to_character_id)
);

-- 某角色主动发起的所有关系，按亲密度倒序
CREATE INDEX idx_rel_from ON relationships (from_character_id, affinity DESC);
-- 某角色被指向的所有关系（含指向用户哨兵的记录），按亲密度倒序
CREATE INDEX idx_rel_to ON relationships (to_character_id, affinity DESC);

CREATE TABLE character_model_bindings (
    character_id   TEXT PRIMARY KEY REFERENCES characters (id) ON DELETE CASCADE,
    provider_id    TEXT NOT NULL DEFAULT '',
    model_id       TEXT NOT NULL DEFAULT '',
    temperature    REAL NOT NULL DEFAULT 0.7,
    max_tokens     INTEGER NOT NULL DEFAULT 2048,
    -- 与 core.models.ModelBinding 对齐的增量列
    source         TEXT NOT NULL DEFAULT 'binding'
                   CHECK (source IN ('binding', 'provider_default', 'fallback')),
    updated_at     TEXT NOT NULL
);

