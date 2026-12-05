# Agent 03（你，角色服务）：人格编译器 + 关系服务

## 公共背景

- 工作区：`C:\Users\Administrator\WorkBuddy\spaces\2026_11_20_21-59-01`
- **V0.1 已完成**：`services/characters/`（角色 CRUD、4 个预置角色）
- **V0.2 已由 Agent 01 修复**：`_try_sqlite_repository` 里 `Database()` 缺 `db_path`
  导致角色不落库的 bug，并加了 `_SQLiteCharacterAdapter` 适配 `list/save` ↔ `list_all/put`。
  **别改回原样，那两处注释说明了为什么。**
- Agent 02 正在建 `relationships` 表（v3 迁移），协议见其任务书的「接口契约」

## 你的文件所有权

- `src/nexus_ai/services/characters/**`
- `src/nexus_ai/services/relationship/**`（新建）
- `tests/characters/**`、`tests/relationship/**`

**禁止**：改 `db/**`、`ui/**`、`core/**`、`services/chat/**`

## 本期职责

### 1. PersonaCompiler（本期的核心价值）

现在角色的 `persona` 只是一个字符串，直接塞进 System Prompt。真正的角色需要
**结构化人格 + 运行时上下文编译**。

新建 `services/characters/persona.py`：

> **重要**：`PersonaSpec` / `PromptContext` / `PersonaCompileResult` **已由 Agent 01
> 放进 `core/models.py`**（共享数据类，已与 `interfaces.py` 同构校验）。
> 你**直接 import 使用**，不要在 `services/characters/persona.py` 里再定义一份——
> 两份定义会导致同构校验失败，且下游拿到的是不同类。
>
> ```python
> from nexus_ai.core.models import PersonaSpec, PromptContext, PersonaCompileResult
> ```
>
> 你的 `PersonaCompiler` 实现放在 `services/characters/persona.py`，
> 负责**编译逻辑**，不负责定义类型。

```python
@dataclass(frozen=True)
class PersonaSpec:
    """结构化人格（共享数据类，已在 core.models）。"""
    identity: str = ""          # 一句话身份："32 岁的花店老板"
    background: str = ""        # 背景故事
    speech_style: str = ""      # 说话风格："话少，多用短句，偶尔用上海话语气词"
    values: tuple[str, ...] = ()       # 在意什么
    taboos: tuple[str, ...] = ()       # 禁忌话题
    quirks: tuple[str, ...] = ()       # 小习惯

@dataclass
class PersonaCompileResult:
    """编译结果（System Prompt + 记忆注入明细）。"""
    prompt: str = ""
    token_estimate: int = 0
    injected_memories: list[Memory] = field(default_factory=list)
    compiler_available: bool = True
    note: str = ""
```

**编译器的对外接口**（协议已在 `interfaces.py` 定义为 `PersonaCompilerProtocol`）：

```python
class PersonaCompiler:
    """把结构化人格 + 记忆 + 关系编译成 System Prompt。

    编译顺序固定（下游与测试依赖这个顺序）：
      1. 身份与背景
      2. 说话风格（含"不要做"的边界）
      3. 记忆（按重要性降序，每条一行，带类型标记）
      4. 对用户的关系与态度（由 affinity/trust/stage 映射成自然语言）
      5. 当前情境（虚拟时间）
      6. 输出约束（长度、语言、不自称 AI）
    """
    def compile(self, context: PromptContext, *, max_tokens: int = 1200
                ) -> PersonaCompileResult: ...
    def estimate_tokens(self, text: str) -> int: ...   # 中文按 1 字 ≈ 1 token 估算
```

**关键要求**：
- 记忆超出 `max_tokens` 时**从最不重要的开始丢弃**，不是截断字符串
- `taboos` 必须编译成明确的负向约束（"绝不主动提及 X"）
- 关系映射示例：`affinity>0.7 & stage=='close'` → "你和用户已经相当熟悉，语气可以随意亲昵"
- 编译结果必须**稳定可复现**（同样的 ctx 编译两次结果完全一致，便于测试）

### 2. RelationshipService

新建 `services/relationship/`，实现以下语义（表由 Agent 02 提供）：

```python
class RelationshipService:
    def get(self, from_character_id: str, to_character_id: str) -> Relationship: ...
    def list_for(self, character_id: str) -> list[Relationship]: ...
    def apply_interaction(
        self, from_character_id: str, to_character_id: str,
        *, sentiment: float, weight: float = 1.0,
    ) -> Relationship:
        """一次互动后更新关系。sentiment ∈ [-1,1] 来自对话情感倾向。

        规则（实现须与此一致，测试会断言）：
          affinity += sentiment * 0.05 * weight，钳制到 [-1, 1]
          trust    += (sentiment * 0.5 + 0.5 - trust) * 0.02 * weight，钳制到 [0, 1]
          stage 由 affinity 与互动次数共同决定：
            affinity >= 0.8 and trust >= 0.7  -> intimate
            affinity >= 0.5                    -> close
            affinity >= 0.2                    -> friend
            affinity >= -0.1                   -> acquaintance
            else                               -> stranger
          阶段只升不降（除非 affinity < -0.3 才回落一档，避免吵架直接变陌生人）
        """
    def estimate_sentiment(self, text: str) -> float:
        """轻量情感估计（无模型依赖）：正负词表打分，返回 [-1,1]。
        与 memory.extract 同风格——确定性、可测试、永远可用。"""
```

### 3. 角色档案扩展

`CharacterServiceImpl` 增加：
- `get_persona(character_id) -> PersonaSpec`（解析 `persona` 字段，失败回退纯文本）
- `save_persona(character_id, spec: PersonaSpec) -> Character`
- `list_preset_personas() -> list[PersonaSpec]`（给 UI 的模板库）

**不得改变已有方法签名**（`list_characters` / `get_character` / `save_character` / `delete_character`）。

## 验收标准

```bash
pytest tests/characters tests/relationship -q

# 编译结果人工检查
python -c "
from nexus_ai.services.characters.persona import PersonaCompiler, PersonaSpec, PromptContext
from nexus_ai.core.models import Character, Memory
c = Character(id='c1', name='林小柔')
spec = PersonaSpec(identity='28岁花店老板', speech_style='语速慢，爱用比喻',
                   taboos=('家人去世',))
ctx = PromptContext(character=c, persona=spec,
                    memories=(Memory(id='m1', character_id='c1', content='用户对花生过敏', kind='fact', importance=0.9),),
                    relationship=None, virtual_now='2026-11-21T09:00:00+00:00')
print(PersonaCompiler().compile(ctx))
"
```

必须能看到 6 个区块、记忆一行一条、禁忌是负向表述。

## 禁止事项

- ❌ 不要在 `persona` 里塞具体模型名或 Provider 信息（人格必须与供应商解耦）
- ❌ 不要让关系服务依赖聊天服务（方向是 chat → relationship，不能反向）
- ❌ 不要改 `interfaces.py` 里已有协议的方法签名；新增能力用**新增方法**
- ❌ 不要调用真实模型做情感判断（必须离线可算）
