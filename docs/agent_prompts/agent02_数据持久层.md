# Agent 02：数据持久层（SQLite）

## 公共背景（必读）
- 项目：Nexus AI —— Windows 桌面 AI 角色交互软件
- 技术栈：Python 3.12+，SQLite（标准库 sqlite3），pytest
- 工作区：`C:\Users\Administrator\WorkBuddy\spaces\2026_11_20_21-59-01`
- **接口契约（唯一事实源）**：`src/nexus_ai/ui/viewmodels/interfaces.py`
  （数据类 Character / ChatMessage / ProviderConfig 等；Agent 01 会在
  `src/nexus_ai/core/models.py` 放置同构副本，若已存在请从 core 导入）
- 铁律：不得修改 `src/nexus_ai/ui/**`；不得修改其他 Agent 的目录；
  回调/方法不得阻塞超过 50ms（UI 会异步调用你）。

## 你的职责
从零实现持久层，供角色/聊天/Provider/设置各服务使用：

1. `src/nexus_ai/db/schema.sql` + 迁移机制（`schema_migrations` 表，版本号递增）
2. 表设计：
   - `characters`（id, name, persona, greeting, tags_json, avatar_color,
     model_id, created_at, updated_at, is_deleted）
   - `chat_messages`（id, character_id, role, content, created_at, metadata_json）
   - `providers`（id, name, provider_type, base_url, api_key, model_id, enabled）
   - `settings_kv`（key PRIMARY KEY, value_json）
3. `src/nexus_ai/db/connection.py`：连接管理——`check_same_thread=False` +
   显式锁，或每线程独立连接（二选一并说明理由）；启用 WAL
4. `src/nexus_ai/db/repositories.py`：Repository 协议 + SQLite 实现：
   - CharacterRepository：list/get/save(upsert)/delete(软删)
   - MessageRepository：append/batch/ByCharacter 分页读取
   - ProviderRepository：list/get/save/delete
   - SettingsRepository：get/set（JSON 序列化）
5. `src/nexus_ai/db/__init__.py` 暴露 `Database` 门面类（初始化、迁移、事务）

## 文件所有权（只能改这些）
- `src/nexus_ai/db/**`、`tests/db/**`

## 并行协作约定
- Agent 03/04/05/07 会依赖 Repository 协议编程；**你先交付协议，再交付实现**。
  若他们先写了内存仓库也不要紧，你的 SQLite 实现满足同一协议即可互换。
- 不要等 Agent 01 的 core/models.py：先在 `db/types.py` 里定义
  `TYPE_CHECKING` 兼容导入（`try: from nexus_ai.core.models import ... except ImportError: 自己定义`），
  保证你能独立测试。

## 验收标准
1. `pytest tests/db` 全通过（含：迁移可重复执行、并发写不死锁、
   1000 条消息分页读取 <50ms、软删后列表不出现）
2. 事务边界清晰：一次保存角色+开场白消息是原子的
3. 无 SQL 注入面（全部参数化）

## 交付
上述文件 + 验收命令输出说明。
