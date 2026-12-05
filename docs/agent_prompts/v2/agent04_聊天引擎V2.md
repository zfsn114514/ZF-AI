# Agent 04（你，聊天引擎）：记忆注入 + 角色日记 + 虚拟时间

## 公共背景

- 工作区：`C:\Users\Administrator\WorkBuddy\spaces\2026_11_20_21-59-01`
- **V0.1 已完成**：`services/chat/`（ChatServiceImpl、流式生成、取消）
- **V0.2 现状（P0 问题，必须知道）**：`services/chat` **完全没有引用 `nexus_ai.db`**，
  `chat_messages` 表建了但没人写 → **聊天记录不落库，重开软件全丢**。
  落库接线由 Agent 08 负责修，你**不要**在 chat 里直接写 SQL，通过注入的
  `MessageRepository` 访问（协议见下）。
- Agent 01 已完成 `services/memory/`，其中 `MemoryServiceImpl.list_memories()`
  是你注入记忆的入口。**先读 `services/memory/service.py` 和 `extract.py`。**
- Agent 02 建 `journals` / `sim_clock` / `sim_events` 表（v4），Agent 03 提供
  `PersonaCompiler` + `RelationshipService`

## 你的文件所有权

- `src/nexus_ai/services/chat/**`
- `src/nexus_ai/services/journal/**`（新建）
- `src/nexus_ai/services/simulation/**`（新建）
- `tests/chat/**`、`tests/journal/**`、`tests/simulation/**`

**禁止**：改 `db/**`（表结构找 Agent 02）、`ui/**`、`services/characters/**`

## 本期职责

### 1. 记忆注入对话（本期的核心价值）

改 `services/chat/service.py` 的 `send_message`：

在调用模型**之前**，按此顺序组装上下文：

```
1. 取角色的 PersonaSpec → PersonaCompiler 编译 System Prompt 骨架
2. 从 MemoryService 取该角色记忆，按 importance 降序
3. 从 RelationshipService 取「角色 → 用户」的关系
4. 编译成完整 System Prompt（token 预算来自设置项 memory.inject_budget_tokens）
5. 拼上最近 N 轮对话（N 来自设置项 chat.history_turns）
6. 调 Provider
```

**注入规则（必须严格实现，测试会断言）**：
- 记忆按 `importance` 降序，**重要性低于 0.3 的不注入**（噪音）
- 超出预算时从尾巴丢，**不许截断单条记忆的字符串**
- 注入的记忆条数上限 = 设置项 `memory.inject_max_items`（默认 8）
- 每条记忆格式：`- [偏好] 用户对花生过敏`（类型用中文，与 `memory_vm.KIND_BADGES` 一致）
- **没有记忆时不出现「记忆」小节**，不要留空标题

**降级要求**：`MemoryService` / `RelationshipService` / `PersonaCompiler`
任一不可用时，退化为原来的纯 persona prompt，**不得抛异常**。

### 2. 对话后的记忆提取与关系更新

生成完成（`on_finished`）后，**异步**执行（不阻塞流式结束）：

```python
# 伪代码，注意顺序与失败隔离
def _post_turn(self, character_id, user_text, assistant_text):
    try:
        candidates = self._memory.extract_candidates(character_id, limit=5)
        if settings.get("memory.auto_extract", True):
            self._memory.remember_many(character_id, candidates)
    except Exception:
        log.exception("自动记忆提取失败")   # 绝不能影响对话本身

    try:
        sentiment = self._relationship.estimate_sentiment(user_text)
        self._relationship.apply_interaction(
            character_id, "__user__", sentiment=sentiment)
    except Exception:
        log.exception("关系更新失败")
```

**要求**：两段各自 try/except，互不影响；失败只记日志。

### 3. JournalService（角色日记）

新建 `services/journal/`：

```python
class JournalService:
    def list_entries(self, character_id: str, limit: int = 30) -> list[JournalEntry]: ...
    def get_or_create_today(self, character_id: str, virtual_now: str) -> JournalEntry: ...
    def append_turn(self, character_id: str, user_text: str, assistant_text: str,
                    virtual_now: str) -> JournalEntry:
        """把一轮对话并入当天日记。

        规则：
          - 同一天多次调用是**追加**到同一条 entry，不是新建
          - content 用第一人称、过去时，例如：
            「今天他问我有没有吃饭。我说吃了。他好像总是记得这些。」
          - mood 由 sentiment 映射：>0.3 愉快 / <-0.3 低落 / 其余 平静
          - 单条日记超过 2000 字时，保留最近内容并加「……」前缀
        """
    def add_manual(self, character_id: str, content: str) -> JournalEntry: ...
    def delete_entry(self, entry_id: str) -> None: ...
```

**注意**：日记是**角色的视角**，不是对话记录的副本。如果没配模型，
就用模板拼接（`今天他提到了{关键词}。{mood 对应的短句}`），
**不要因为没模型就返回空**。

### 4. SimulationService（虚拟时间）

新建 `services/simulation/`：

```python
class SimulationService:
    def now(self, character_id: str) -> str:
        """返回角色的虚拟当前时间。

        离线推进算法（ADR-05，必须严格实现）：
          elapsed_real = real_now - clock.last_real_time
          virtual_now  = clock.virtual_now + elapsed_real * clock.speed
          推进后立即 upsert 回库
        """
    def advance(self, character_id: str, seconds: float) -> str: ...
    def tick(self, character_id: str) -> list[SimEvent]:
        """按虚拟时间生成生活事件（确定性，不依赖模型）。

        每推进 1 小时最多生成 1 条事件；事件从活动池按 (character_id, 小时) 哈希选取，
        保证同一角色同一小时结果稳定、不同角色不同。
        活动池示例：'在整理花材'、'泡了杯茶'、'翻了会儿书'、'望着窗外发呆'
        """
    def list_events(self, character_id: str, limit: int = 50) -> list[SimEvent]: ...
```

**验收要点**：关掉软件 3 小时再打开，`now()` 返回的时间必须比关闭时晚 3 小时，
且 `list_events` 里出现这段时间生成的事件。

## 验收标准

```bash
pytest tests/chat tests/journal tests/simulation -q

# 记忆注入人工验证
python -c "
# 构造一个带记忆的角色，send_message 前打印组装好的 prompt
# 断言：包含记忆小节、按重要性排序、低重要性记忆不出现
"

# 离线推进验证（关键）
python -c "
from nexus_ai.services.simulation import create_simulation_service
s = create_simulation_service()
t1 = s.now('char-lin')
import time; time.sleep(1)
t2 = s.now('char-lin')
assert t2 > t1, (t1, t2)
print('ok', t1, '->', t2)
"
```

## 禁止事项

- ❌ 不要在 chat 服务里写 SQL 或 import `nexus_ai.db`（用注入的仓储）
- ❌ 不要让记忆注入失败导致对话发不出去（必须 try/except 降级）
- ❌ 不要在 UI 线程做提取/日记生成（放线程池）
- ❌ 不要让日记内容泄漏角色不该知道的信息（只写角色视角能看到的事）
- ❌ 不要改 `MemoryServiceImpl` 的既有方法（可以用它的公开方法）
