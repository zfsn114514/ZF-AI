# Agent 02（你，数据持久层）：V0.2 新增四组业务表

## 公共背景（必读）

- 项目：Nexus AI —— Windows 桌面 AI 角色交互软件
- 技术栈：Python 3.12+ / PySide6 6.12 / SQLite / pytest
- 工作区：`C:\Users\Administrator\WorkBuddy\spaces\2026_11_20_21-59-01`
- **V0.1 已完成**：`src/nexus_ai/db/**`（连接管理、迁移机制、4 张表、4 个仓储），
  `tests/db/**` 全绿
- **V0.2 已由 Agent 01 追加**：`schema_memory.sql`（v2 迁移）+ `SQLiteMemoryRepository`
  + `Database.memories`。**这是你的 v3/v4 迁移的直接范本，先读它再动手**

## 你的文件所有权（只能改这些）

- `src/nexus_ai/db/**`
- `tests/db/**`

**禁止**：改 `services/**`、`ui/**`、`core/**`（`core/models.py` 只由 Agent 01 改）。
你需要的模型类，一律先在 `db/types.py` 用 `try: from nexus_ai.core.models import ...`
+ 回退定义的方式接进来，等 Agent 01 补 core 定义后自动切换。

## 本期职责（按优先级）

### 1. v3 迁移：`schema_relationship.sql`

```sql
-- 关系是有方向的：A 对 B 的态度 ≠ B 对 A 的态度（ADR-04）
CREATE TABLE relationships (
    id             TEXT PRIMARY KEY,
    from_character_id TEXT NOT NULL REFERENCES characters (id) ON DELETE CASCADE,
    to_character_id   TEXT NOT NULL REFERENCES characters (id) ON DELETE CASCADE,
    affinity       REAL NOT NULL DEFAULT 0.0
                   CHECK (affinity >= -1.0 AND affinity <= 1.0),   -- -1 厌恶 ~ +1 亲密
    trust          REAL NOT NULL DEFAULT 0.5 CHECK (trust >= 0.0 AND trust <= 1.0),
    stage          TEXT NOT NULL DEFAULT 'stranger'
                   CHECK (stage IN ('stranger','acquaintance','friend','close','intimate')),
    last_interaction_at TEXT NOT NULL DEFAULT '',
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    UNIQUE (from_character_id, to_character_id)
);
CREATE INDEX idx_rel_from ON relationships (from_character_id, affinity DESC);

-- 角色 → 模型绑定：不同角色绑不同模型（ADR-01）
CREATE TABLE character_model_bindings (
    character_id   TEXT PRIMARY KEY REFERENCES characters (id) ON DELETE CASCADE,
    provider_id    TEXT NOT NULL DEFAULT '',
    model_id       TEXT NOT NULL DEFAULT '',
    temperature    REAL NOT NULL DEFAULT 0.7,
    max_tokens     INTEGER NOT NULL DEFAULT 2048,
    updated_at     TEXT NOT NULL
);
```

**注意**：`to_character_id` 允许指向**用户**（用固定哨兵 id `"__user__"`），
所以这一列**不要**加外键约束，只对 `from_character_id` 加。请用注释说明这一点。

### 2. v4 迁移：`schema_life.sql`

```sql
-- 角色日记：由对话/事件自动生成，也可手动添加
CREATE TABLE journals (
    id           TEXT PRIMARY KEY,
    character_id TEXT NOT NULL REFERENCES characters (id) ON DELETE CASCADE,
    entry_date   TEXT NOT NULL,              -- 'YYYY-MM-DD'（角色本地日）
    content      TEXT NOT NULL,
    mood         TEXT NOT NULL DEFAULT '',
    source       TEXT NOT NULL DEFAULT 'auto' CHECK (source IN ('auto','manual')),
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);
CREATE INDEX idx_journal_char_date ON journals (character_id, entry_date DESC);

-- 虚拟时钟：每个角色独立推进，关闭软件后按真实时间差补算（ADR-05）
CREATE TABLE sim_clock (
    character_id   TEXT PRIMARY KEY REFERENCES characters (id) ON DELETE CASCADE,
    virtual_now    TEXT NOT NULL,      -- ISO8601 UTC，角色的"当下"
    last_real_time TEXT NOT NULL,      -- 上次推进的真实时刻
    speed          REAL NOT NULL DEFAULT 1.0 CHECK (speed > 0),
    updated_at     TEXT NOT NULL
);

-- 生活事件流：角色在虚拟时间里"做过什么"
CREATE TABLE sim_events (
    id           TEXT PRIMARY KEY,
    character_id TEXT NOT NULL REFERENCES characters (id) ON DELETE CASCADE,
    at           TEXT NOT NULL,        -- 虚拟时间
    kind         TEXT NOT NULL DEFAULT 'activity',
    summary      TEXT NOT NULL,
    created_at   TEXT NOT NULL
);
CREATE INDEX idx_sim_event_char ON sim_events (character_id, at DESC);
```

### 3. 四个仓储（`repositories.py` 追加，风格照 `SQLiteMemoryRepository`）

每个仓储至少提供：

| 仓储 | 方法 |
| --- | --- |
| `SQLiteRelationshipRepository` | `get(from_id, to_id)`、`list_from(character_id)`、`list_to(character_id)`、`upsert(rel)`、`delete(id)` |
| `SQLiteModelBindingRepository` | `get(character_id)`、`upsert(binding)`、`delete(character_id)` |
| `SQLiteJournalRepository` | `list(character_id, limit)`、`get(id)`、`add(entry)`、`update(id, changes)`、`delete(id)`（软删，加 `is_deleted` 列） |
| `SQLiteSimClockRepository` | `get(character_id)`、`upsert(clock)`、`append_event(event)`、`list_events(character_id, limit)` |

**硬性要求**：
- 全部 SQL 参数化，禁止字符串拼接
- 时间统一 ISO8601 UTC 文本（复用 `utc_now_iso()`）
- `update` 用列白名单（照抄 `SQLiteMemoryRepository._UPDATABLE` 的做法）
- `Database.__init__` 挂载：`self.relationships` / `self.bindings` / `self.journals` / `self.sim_clock`
- 迁移后 `db.version()` 应为 **4**

### 4. 迁移幂等性测试

老库（v2）升级到 v4 后：
- 已有 `memories` 数据不丢
- 重复 `migrate()` 不报错、不改结构

## 接口契约（下游依赖，不得改签名）

```python
class RelationshipRepository(Protocol):
    def get(self, from_character_id: str, to_character_id: str) -> Relationship | None: ...
    def list_from(self, character_id: str) -> list[Relationship]: ...
    def list_to(self, character_id: str) -> list[Relationship]: ...
    def upsert(self, rel: Relationship) -> Relationship: ...
    def delete(self, relationship_id: str) -> None: ...
```

Agent 03 会面向这个协议编程。**修改前必须走 `docs/contract_requests.md` 流程。**

## 验收标准（自己跑通再交付）

```bash
# 1. 迁移正确
python -c "from nexus_ai.db import Database; d=Database('tmp.db'); print(d.version())"   # 4

# 2. 老库升级不丢数据
python -c "
from nexus_ai.db import Database
# 先用 v2 库（现有 nexus.db）验证
d = Database(r'%APPDATA%/NexusAI/nexus.db')
print('version', d.version(), 'memories', d.memories.count('char-lin'))
"

# 3. 全部测试绿
pytest tests/db tests/memory tests/core -q
```

## 交付物

1. 两个新迁移 SQL 文件 + `migrations.py` 追加 v3/v4（**不得修改 v1/v2 内容**）
2. `repositories.py` 四个仓储 + 协议 + `__all__`
3. `db/__init__.py` 挂载四个新仓储
4. `tests/db/test_relationship_repo.py` / `test_journal_repo.py` / `test_sim_clock_repo.py`
   每个至少覆盖：正常 CRUD、软删除、排序、外键级联、唯一约束冲突
5. 一段给下游的说明：`docs/db_v2_changes.md`（新增了什么表、什么方法、如何接线）

## 禁止事项

- ❌ 不要改 `schema.sql` / `schema_memory.sql`（已发布，改会破坏老库升级路径）
- ❌ 不要写业务逻辑（关系阶段如何演进、日记如何生成属 Agent 03/04）
- ❌ 不要给 `to_character_id` 加外键
- ❌ 交付时不得有任何 TODO 或未实现的桩方法

## 你的模型从哪来

**Agent 01 已把以下数据类加进 `core/models.py`，你直接 import 即可**
（`from nexus_ai.core.models import Relationship, JournalEntry, SimEvent, ModelBinding`）：

```python
@dataclass
class Relationship:
    id: str = ""
    from_character_id: str = ""
    to_character_id: str = ""
    affinity: float = 0.0
    trust: float = 0.0
    stage: str = "stranger"
    interactions: int = 0
    last_interaction: str = ""
    note: str = ""

@dataclass
class JournalEntry:
    id: str = ""
    character_id: str = ""
    entry_date: str = ""          # YYYY-MM-DD
    content: str = ""
    mood: str = "calm"            # happy / calm / low
    created_at: str = ""

@dataclass
class SimEvent:
    id: str = ""
    character_id: str = ""
    event_at: str = ""            # ISO 时间串
    summary: str = ""
    kind: str = "activity"

@dataclass
class ModelBinding:
    character_id: str = ""
    provider_id: str = ""
    model_id: str = ""
    temperature: float = 0.7
    max_tokens: int = 2048
    source: str = "binding"       # binding / provider_default / fallback
```

**注意**：`SimClock`（虚拟时钟）没有放进 core —— 它是纯粹的持久化模型，
由你在 `db/types.py` 里定义并使用即可（`db/types.py` 有 try/except 回退机制，
core 未就绪时不影响你独立测试）。

**字段以 core 为准**：如果你的表设计与上述字段有出入，以 core 的定义为准，
在 `docs/contract_requests.md` 记一条说明，不要擅自改 core（改了会让
`tests/core/test_models.py` 的同构校验失败）。
