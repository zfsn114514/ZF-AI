# Agent 05：Provider/模型管理服务（ProviderService 实现）

## 公共背景（必读）
- 项目：Nexus AI —— Windows 桌面 AI 角色交互软件
- 技术栈：Python 3.12+，HTTP 客户端自选（httpx 推荐），pytest
- 工作区：`C:\Users\Administrator\WorkBuddy\spaces\2026_11_20_21-59-01`
- **接口契约（唯一事实源）**：`src/nexus_ai/ui/viewmodels/interfaces.py`
  —— 你要实现其中的 `ProviderService` 协议：
  - `get_status() -> ProviderStatus` / `subscribe_status(callback)`
  - `list_providers / save_provider / delete（契约里没有 delete，如需请提需求）`
  - `test_connection(config, on_result) -> test_id` / `cancel_test(test_id)`
  线程契约：on_result / 状态回调可从任意线程发起；test_connection 立即返回。
  ProviderStatus.state ∈ {disconnected, connecting, connected, error}。
- 语义基准：`src/nexus_ai/ui/viewmodels/mocks.py` 的 `MockProviderService`。
- UI 侧已有完整的连接测试界面（loading/成功/失败/取消四态），直接对齐即可。
- 铁律：不得修改 `src/nexus_ai/ui/**`；不得修改其他 Agent 目录。

## 你的职责
1. `src/nexus_ai/services/providers/client.py`：HTTP 客户端
   - OpenAI 兼容：`GET /models` 验证 + 可选 `POST /chat/completions` 探活
   - Ollama：`GET /api/tags`（模型列表）、`GET /api/version`
   - 连接/读超时、代理环境变量尊重、API Key 走 `Authorization: Bearer`
   - 失败映射为中文可读信息（超时/DNS/401/403/404/5xx/SSL）
2. `src/nexus_ai/services/providers/service.py`：`ProviderServiceImpl`
   - test_connection：后台线程执行，支持取消（Event），结果
     ConnectionTestResult(ok, message, latency_ms, model_list)
   - 状态机：保存/切换配置 → connecting → 探活成功 connected / 失败 error；
     状态变化广播给 subscribe_status 的所有回调
   - 心跳监控（可选，间隔可配，默认关闭）：定期探活维持 connected/error
   - 多 Provider：以 enabled 的第一个为"当前生效"
3. `src/nexus_ai/services/providers/repository.py`：内存兜底
   （Agent 02 的 SQLite 仓库就绪后由工厂切换）
4. `tests/services/providers/**`：用本地 http.server 起假 API
   （正常/401/超时/慢响应）测：成功、失败映射、取消、状态广播

## 文件所有权（只能改这些）
- `src/nexus_ai/services/providers/**`、`tests/services/providers/**`

## 并行协作约定
- Agent 04（聊天引擎）会消费你的 client 发起对话；请把客户端设计为
  独立可导入的函数/类（不依赖 service 状态），并在 `__init__.py` 暴露。
- 仓库接口面向抽象，不直接 import nexus_ai.db。

## 验收标准
1. `pytest tests/services/providers` 全通过
2. `isinstance(obj, ProviderService)` 通过
3. 取消延迟 < 200ms；探活失败不影响其他方法
4. base_url 填 `https://invalid.x` 时 10s 内 on_result 报错（非阻塞）

## 交付
上述文件 + 验收输出说明。
