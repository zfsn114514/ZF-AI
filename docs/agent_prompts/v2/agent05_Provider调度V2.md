# Agent 05（你，Provider 服务）：角色级模型路由 + 资源调度

## 公共背景

- 工作区：`C:\Users\Administrator\WorkBuddy\spaces\2026_11_20_21-59-01`
- **V0.1 已完成**：`services/providers/`（ProviderServiceImpl、连接测试、状态订阅）
- **注意**：`services/providers/__init__.py` **没有 `create_provider_service` 工厂**，
  现在靠 `bootstrap.py` 的"实现类探测"才接上。请补一个工厂（见职责 4），
  让 `runtime/registry.py` 也能正常探测。
- Agent 02 建 `character_model_bindings` 表（v3），让"每个角色绑不同模型"成为可能

## 你的文件所有权

- `src/nexus_ai/services/providers/**`
- `tests/providers/**`

**禁止**：改 `db/**`、`ui/**`、`services/chat/**`

## 本期职责

### 1. ModelRouter：角色 → 模型的解析

新建 `services/providers/router.py`：

```python
@dataclass(frozen=True)
class ResolvedModel:
    provider_id: str
    model_id: str
    temperature: float
    max_tokens: int
    source: Literal["binding", "provider_default", "fallback"]

class ModelRouter:
    """按角色解析出该用哪个 Provider + 哪个模型。

    解析优先级（必须严格按此顺序）：
      1. character_model_bindings 里该角色的绑定（且 provider 存在且 enabled）
      2. providers 表里第一个 enabled 的 Provider 的默认 model_id
      3. 空 ResolvedModel（source='fallback'）—— 调用方据此提示"未配置模型"

    绑定指向的 Provider 被删除或禁用时，**不能抛异常**，静默降级到第 2 级，
    并在 ResolvedModel.source 中体现。
    """
    def resolve(self, character_id: str) -> ResolvedModel: ...
    def bind(self, character_id: str, provider_id: str, model_id: str,
             temperature: float = 0.7, max_tokens: int = 2048) -> None: ...
    def unbind(self, character_id: str) -> None: ...
    def list_bindings(self) -> dict[str, ResolvedModel]: ...
```

**这是"不同角色用不同模型"的落地机制**：林小柔可以绑本地 Ollama 小模型（快、便宜），
另一个角色绑云端大模型（质量高）。UI 侧由 Agent 09 在角色编辑器里提供选择。

### 2. 模型资源调度（本地模型不能强杀）

新建 `services/providers/resource.py`：

```python
UnloadOutcome = Literal["unloaded", "skipped", "refused", "deferred"]

@dataclass(frozen=True)
class Lease:
    provider_id: str
    model_id: str
    lease_id: str

class ModelResourceManager:
    """按 capability 管理模型的加载与释放。

    铁律（ADR-07，写进代码注释）：
      **绝不**调用 os.kill / taskkill / 进程终止 API。
      LM Studio、Ollama 这类外部服务的模型加载状态由它们自己管理，
      我们能做的只有"请求卸载"，结果是四态之一，不是布尔成功。

    策略：
      - acquire() 记租约（同一 (provider, model) 可被多个租约共享）
      - release() 减租约；租约归零时尝试 unload
      - 超出并发额度时按 priority 排队，排队超时返回 ResourceBusyError
      - 尝试 unload 前检查 provider.capabilities.supports_forced_unload：
        为 False 则直接返回 "skipped"，不做任何尝试
    """
    async def acquire(self, provider_id: str, model_id: str,
                      *, priority: str = "normal",
                      timeout: float = 30.0) -> Lease: ...
    async def release(self, lease: Lease) -> UnloadOutcome: ...
    def status(self) -> dict: ...   # 各 provider 的模型数、活跃租约、排队数
```

### 3. 并发与限流

- 同一 Provider 同时进行的请求数上限可配（默认本地 1、云端 4）
- 超过上限时排队，**不抛错**（除非超时）
- 排队时长计入 `status()` 便于 UI 展示

### 4. 补工厂函数

`services/providers/__init__.py` 加：

```python
def create_provider_service() -> ProviderServiceImpl:
    """零参工厂，供 runtime.registry 与 bootstrap 探测。"""
```

同样地，如果 `services/chat` / `services/voice` 缺工厂，**不要替他们加**，
在 `docs/contract_requests.md` 记一条给对应 Agent。

## 验收标准

```bash
pytest tests/providers -q

# 路由优先级验证
python -c "
from nexus_ai.services.providers.router import ModelRouter
r = ModelRouter()
print(r.resolve('char-lin'))       # 未绑定时应是 provider_default 或 fallback
r.bind('char-lin', 'p1', 'qwen2.5:7b', 0.8, 1024)
print(r.resolve('char-lin'))       # source='binding'
"

# 不得出现进程终止（代码审查项）
grep -rn "os.kill\|taskkill\|TerminateProcess\|SIGKILL" src/nexus_ai/services/providers/ && echo "违规！"
```

## 禁止事项

- ❌ **绝对禁止**任何形式的进程终止（含 `subprocess` 调 `taskkill`、`psutil.terminate`）
- ❌ 不要假设外部 Provider 一定允许卸载（`unload` 返回四态，不是 bool）
- ❌ 不要在 Provider 不可用时抛异常给 UI（返回带 source 的降级结果）
- ❌ 不要把模型名硬编码在人格/角色相关代码里
- ❌ 不要改 `ProviderConfig` 数据类字段（`ui/viewmodels/interfaces.py` 里已固化）
