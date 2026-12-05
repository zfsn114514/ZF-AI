# Provider 服务（Agent 05）

实现 UI 契约中的 `ProviderService` 协议（`src/nexus_ai/ui/viewmodels/interfaces.py`），
语义基准为 `MockProviderService`，替换后 UI 无需任何改动。

**V0.1**：连接测试 / 状态订阅 / 探活客户端。
**V0.2**：角色级模型路由（`ModelRouter`）+ 模型资源调度（`ModelResourceManager`）。

## 文件结构

| 文件 | 内容 |
| --- | --- |
| `client.py` | 独立可导入的 HTTP 探活客户端（**不依赖 service 状态**，Agent 04 可直接复用） |
| `repository.py` | `ProviderRepository` / `ModelBindingRepository` 协议 + 内存兜底 + SQLite 适配器 |
| `service.py` | `ProviderServiceImpl`：状态机 / test_connection / 取消 / 广播 / 可选心跳 |
| `router.py` | `ModelRouter`：角色 → Provider + 模型的三级解析 |
| `resource.py` | `ModelResourceManager`：租约 / 并发限额 / 优先级排队 / 请求式卸载 |

## client.py —— 探活客户端

```python
from nexus_ai.services.providers import probe_provider, fetch_model_list

result = probe_provider(provider_config, timeout=10.0)   # ProbeResult(ok, message, latency_ms, model_list)
models = fetch_model_list(provider_config)               # 失败抛 ProviderProbeError
```

* **OpenAI 兼容**：`GET {base}/models` 验证 + 可选 `POST {base}/chat/completions` 探活（`chat_probe=True`）。
* **Ollama**：`GET /api/version` + `GET /api/tags`（模型列表）。
* API Key 经 `Authorization: Bearer` 携带；`trust_env=True` 尊重 `HTTP_PROXY`/`HTTPS_PROXY`/`NO_PROXY`。
* 超时：总预算（`timeout` 秒）+ 连接 5s / 读 8s 上限，逐请求按剩余预算收缩。
* 取消：传 `threading.Event`，飞行中的请求也能在 ~200ms 内返回（守护线程承接遗留请求）。
* 失败统一映射为中文可读信息，`ProviderProbeError.kind ∈ {timeout, dns, auth(401), forbidden(403), not_found(404), server(5xx), ssl, connection, invalid_url, cancelled, ...}`。

## service.py —— ProviderServiceImpl

```python
svc = ProviderServiceImpl(
    repository=None,            # 缺省用内存仓储；可注入 SQLite 仓储
    probe_timeout=10.0,
    chat_probe=False,           # True 时 test_connection 额外做对话探活
    heartbeat_interval=None,    # 心跳间隔（秒）；None=关闭（默认）
)
```

* `test_connection(config, on_result) -> test_id`：立即返回；后台线程探测，`on_result`
  恰好回调一次（成功 / 失败 / 取消）。`cancel_test(test_id)` 取消延迟 < 200ms。
* 状态机：保存/切换启用配置 → `connecting` → 探活成功 `connected` / 失败 `error`；
  完成时若生效配置已被替换则不覆盖新状态（无竞态）。
* 多 Provider：保存启用的配置即成为"当前生效"；禁用生效配置则回退到下一个 enabled。
* `subscribe_status(callback)`：状态变化广播所有回调；回调可能来自任意线程（UI 侧负责 marshal）。
* 心跳（可选，默认关闭）：定期探活维持 `connected`/`error`；`close()` 停止。

## router.py —— ModelRouter（角色级模型路由）

```python
from nexus_ai.services.providers import ModelRouter

router = ModelRouter(providers, bindings)     # 均为可选；缺省时降级工作
router.bind("char-lin", "p1", "qwen2.5:7b", temperature=0.8, max_tokens=1024)
resolved = router.resolve("char-lin")         # ResolvedModel(...)
```

解析优先级（严格）：

| 级别 | 条件 | `source` |
| --- | --- | --- |
| 1 | 该角色的绑定，且其 Provider 存在且 enabled | `binding` |
| 2 | 第一个 enabled 的 Provider 的默认 `model_id` | `provider_default` |
| 3 | 无可用模型（空结果） | `fallback` |

* **静默降级**：绑定的 Provider 被删除或禁用时**不抛异常**，自动降到第 2/3 级，
  `source` 立即反映真实来源，调用方无需再查绑定表。
* **无法判定**：未配置 Provider 目录时无从判断绑定有效性，此时尊重已有绑定
  （`source='binding'`），避免把"尚未配置"误判成"配置失效"。
* **绝不向 UI 抛异常**：存储层故障时 `resolve()` 返回 `fallback` 结果。
* 绑定持久化走 `character_model_bindings` 表（Agent 02 v3）：按列名映射，
  表不存在时自动退化为内存绑定（功能可用、不落盘）。

## resource.py —— ModelResourceManager（模型资源调度）

```python
manager = ModelResourceManager(providers, concurrency={"p1": 2})
lease = await manager.acquire("p1", "qwen2.5:7b", priority="high", timeout=30)
try:
    ...
finally:
    outcome = await manager.release(lease)    # 四态之一
```

* **ADR-07 铁律**：**绝不**调用 `os.kill` / `taskkill` / `TerminateProcess` /
  `SIGKILL` 等任何进程终止 API。卸载只是"**请求**"，结果为四态：
  `unloaded` / `skipped` / `refused` / `deferred`（不是布尔值）。
  `supports_forced_unload=False` 时**连尝试都不做**，直接返回 `skipped`。
  代码审查由 `tests/providers/test_resource.py` 的 AST 检查兜底。
* **并发限额**：同一 Provider 同时进行的请求数上限可配——本地（Ollama /
  LM Studio）默认 1，云端默认 4；`concurrency=` 可逐 Provider 覆盖。
* **排队不抛错**：超出上限时排队，按 `priority`（high > normal > low）、
  同级先来先到；只有排队超时才抛 `ResourceBusyError`。
* **租约共享**：同一 `(provider, model)` 可被多个租约持有；最后一个租约释放时
  才尝试卸载。
* **status()**：各 Provider 的 `kind` / `max_concurrency` / `active_leases` /
  `queued` / `models` / `avg_wait_ms` / `max_wait_ms`，便于 UI 展示排队情况。

## 工厂函数

```python
from nexus_ai.services.providers import (
    create_provider_service,        # 零参，runtime.registry 按约定名探测
    create_model_router,
    create_model_resource_manager,
)
```

`create_provider_service()` 优先接入 Agent 02 的 SQLite `providers` 表，
未就绪时用内存仓库兜底，**永不抛异常**。

## 验收结果

V0.1（`pytest tests/services/providers` → 29 passed）：

1. ✅ 全部测试通过（连续 3 次运行稳定）
2. ✅ `isinstance(ProviderServiceImpl(), ProviderService)` 为 True（runtime_checkable 协议）
3. ✅ `cancel_test` 延迟 < 200ms；探活失败不影响其他方法（error 态下 list/save 正常）
4. ✅ `base_url=https://invalid.x`：`test_connection` 立即返回（< 1s），10s 内 `on_result` 收到中文错误

V0.2（`pytest tests/providers` → 42 passed）：

1. ✅ 路由优先级：`binding` > `provider_default` > `fallback`，含 Provider 被
   删除/禁用的静默降级
2. ✅ 资源调度：本地并发 1 / 云端并发 4、超限排队不抛错、排队超时抛
   `ResourceBusyError`、优先级顺序生效
3. ✅ 卸载四态齐全；AST 审查确认包内无任何进程终止调用或相关 import
4. ✅ `create_provider_service()` 被 `runtime.registry` 探测为 `real` 槽位

测试基建：`tests/services/providers/fake_server.py` 用标准库 `http.server` 起本地假 API，
支持 401/403/404/503、慢响应、取消等场景，无外部网络依赖；
`tests/providers/` 覆盖路由、资源调度与工厂装配（异步用例用 `asyncio.run` 驱动，
不依赖 pytest-asyncio 模式配置）。
