# Agent 08（你，集成联调）：修接线 + 全槽位打通【本期的最高优先级】

## 公共背景

- 工作区：`C:\Users\Administrator\WorkBuddy\spaces\2026_11_20_21-59-01`
- V0.1 交付后实测，发现**两个 P0 级接线故障让产品本质上不可用**：

| # | 故障 | 后果 |
| --- | --- | --- |
| P0-1 | `services/characters` 调 `Database()` 缺 `db_path`；且 `CharacterRepository` 协议（`list_all/put/is_empty`）与持久层（`list/save`）方法名不匹配 | 角色从不落库，**重启后角色消失** |
| P0-2 | `services/chat` 完全没有引用 `nexus_ai.db` | 聊天记录从不落库，**重启后对话全丢**，记忆/日记拿不到任何数据 |

**P0-1 已由 Agent 01 修复并验证**（`_SQLiteCharacterAdapter` + `get_app_paths().db_path`），
**你不要改回去，也不要重复修**。你的任务是 **P0-2 以及后续所有接线**。

- `services/chat` / `services/providers` / `services/voice` 三个模块**缺零参工厂**，
  现在靠 `bootstrap.py` 的"实现类探测"才勉强接上；`runtime/registry.py`
  走工厂路径时会全部降级为 Mock

## 你的文件所有权

- `bootstrap.py`、`main.py`
- `src/nexus_ai/runtime/**`
- `tests/integration/**`（新建）
- `docs/contract_requests.md`（所有人共用的请求台账，你负责维护格式）

**禁止**：改 `services/**`、`db/**`、`ui/**`、`core/**`。发现别人的 bug 就记账单，
不要自己动手——否则并行开发必然冲突。

## 本期职责

### 1. 修复聊天落库（P0-2）

`services/chat` 是 Agent 04 的文件，**你不动它**。你的做法是：

在 `bootstrap.py` 组装 `chat` 槽位时，把持久层仓储**注入**进去：

```python
# bootstrap.py 内，组装 chat 之前
db = _build_database(paths.db_path)      # 单例，供多槽位共享
if db is not None:
    extra_kwargs["message_repository"] = db.messages
    extra_kwargs["character_repository"] = db.characters
```

如果 `ChatServiceImpl` 的构造函数不接受这些参数，**在 `docs/contract_requests.md`
写给 Agent 04 的请求**，并先用 `probe_overrides` 做临时适配（
`registry.ServiceRegistry(probe_overrides={"chat": ...})` 已支持）。
**不要直接改 Agent 04 的文件。**

### 2. 数据库单例

现在每个槽位各自 `Database(path)`，会开多份连接池。改为：

```python
@functools.lru_cache(maxsize=4)
def _database_singleton(db_path: str) -> "Database": ...
```

并在 `shutdown_services()` 里统一 `close()`。

### 3. 补齐槽位（11 个）

`bootstrap.SLOTS` 与 `runtime/registry.SLOT_CONVENTIONS` 都要扩到：

| 槽位 | 协议 | 工厂 |
| --- | --- | --- |
| characters | CharacterService | ✅ 已有 |
| chat | ChatService | ✅ 已有 |
| providers | ProviderService | ✅ 已有 |
| settings | SettingsService | ✅ 已有 |
| voice | VoiceService | ✅ 已有 |
| memory | MemoryService | ✅ 已由 Agent 01 接入 |
| relationship | RelationshipService | `services.relationship.create_relationship_service`（Agent 03） |
| journal | JournalService | `services.journal.create_journal_service`（Agent 04） |
| simulation | SimulationService | `services.simulation.create_simulation_service`（Agent 04） |
| persona | PersonaCompiler | `services.characters.persona.create_persona_compiler`（Agent 03） |
| router | ModelRouter | `services.providers.router.create_model_router`（Agent 05） |

**注意**：`Services` 数据类的槽位**已由 Agent 01 预置**（`relationship` /
`journal` / `simulation` / `persona` 四个字段已存在，带默认值 None）。
**你不要改 `ui/viewmodels/interfaces.py`**——只需在本模块的槽位表里注册，
`Services(**values)` 会自动装配。同理，`core/models.py` 里的
`Relationship` / `JournalEntry` / `SimEvent` / `ModelBinding` 也已就位，
你直接 `from nexus_ai.core.models import ...` 即可。

### 4. 端到端冒烟脚本

新建 `tests/integration/test_end_to_end.py`，覆盖**用户真正会做的操作序列**：

```python
def test_data_survives_restart(tmp_path):
    """模拟：建角色 → 发消息 → 加记忆 → 关闭 → 重开 → 数据都在。"""
    # 第一段进程内
    ...
    # 丢弃所有服务实例，重新 build_services()
    ...
    # 断言角色、消息、记忆都还在

def test_memory_reaches_prompt(tmp_path):
    """有记忆的角色发消息时，组装出的 prompt 必须包含该记忆。"""

def test_all_slots_real(tmp_path):
    """11 个槽位全部是 real，不允许有任何 mock 兜底。"""

def test_shutdown_releases_resources():
    """shutdown_services() 后无残留线程、无文件句柄泄漏。"""
```

### 5. 维护契约请求台账

新建 `docs/contract_requests.md`，格式：

```markdown
## [OPEN] Agent 08 → Agent 04
- 需要：`ChatServiceImpl.__init__` 接受 `message_repository` 可选参数
- 原因：聊天记录需要落库（P0-2）
- 期望签名：`def __init__(self, provider=None, *, message_repository=None, character_repository=None)`
- 状态：待处理
```

有请求就记，处理完改 `[CLOSED]`。**这是并行开发的唯一协调机制，必须认真维护。**

## 验收标准

```bash
# 1. 全部 11 槽位真实接入
python main.py --smoke-exit 2
# 日志里应有 11 行 source=real，0 行 mock

# 2. 数据跨重启存活（本期最重要的验收）
pytest tests/integration -q

# 3. 全量测试不回归
pytest tests/core tests/ui tests/memory -q
```

## 禁止事项

- ❌ 不要修改 `services/**` 下任何文件（发现 bug 记台账）
- ❌ 不要用 try/except 把接线失败吞掉只留 debug 日志——**必须 warning 且进装配报告**
- ❌ 不要为了让测试绿而放宽断言（比如把"11 个 real"改成"至少 5 个"）
- ❌ 不要在 `bootstrap.py` 里写业务逻辑（只做组装与生命周期）
- ❌ 不要重复修 Agent 01 已修好的角色落库问题
