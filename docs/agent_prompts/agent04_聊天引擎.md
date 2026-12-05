# Agent 04：聊天引擎与流式生成（ChatService 实现）

## 公共背景（必读）
- 项目：Nexus AI —— Windows 桌面 AI 角色交互软件
- 技术栈：Python 3.12+，异步：后台线程或 asyncio（项目用 qasync，两者都可）
- 工作区：`C:\Users\Administrator\WorkBuddy\spaces\2026_11_20_21-59-01`
- **接口契约（唯一事实源）**：`src/nexus_ai/ui/viewmodels/interfaces.py`
  —— 你要实现其中的 `ChatService` 协议：
  - `get_history(character_id) -> list[ChatMessage]`
  - `send_message(character_id, history, text, *, on_chunk, on_finished, on_error) -> generation_id`
  - `cancel_generation(generation_id)`
  线程契约：**on_chunk/on_finished/on_error 可从任意线程回调**（UI 会 marshal）；
  send_message 必须立即返回；取消后仍要回调一次 on_finished。
- 语义基准：`src/nexus_ai/ui/viewmodels/mocks.py` 的 `MockChatService`
  （用户消息与助手占位消息立即入库、流式分片、取消收敛为 on_finished）。
- 铁律：不得修改 `src/nexus_ai/ui/**`；不得修改其他 Agent 目录。

## 你的职责
1. `src/nexus_ai/services/chat/engine.py`：生成引擎
   - 拼装 system prompt：注入角色 persona/greeting（人格由角色数据驱动，
     **不得在引擎里硬编码人格**）
   - 上下文窗口管理：history 超长时截断（保留 system + 最近 N 轮）
2. `src/nexus_ai/services/chat/client.py`：**OpenAI 兼容流式客户端**
   - `POST {base_url}/chat/completions`，`stream=true`，解析 SSE
     `data: {...choices[0].delta.content}`
   - 超时（连接 10s / 首字节 30s / 总时长可配）、重试 1 次、
   - `cancel()`：关闭连接（用 httpx 或 requests+iter_lines，说明选型）
3. `src/nexus_ai/services/chat/service.py`：`ChatServiceImpl`
   - 后台线程执行生成；每收到一个 delta 调 on_chunk；
   - 正常结束/取消：assistant 消息落库（经 Repository 协议）+ on_finished；
   - 异常（网络、超时、4xx/5xx）：on_error(中文可读信息)，不落库半截消息
     （或标记 error 字段，说明你的选择）
   - 同一角色同时只允许一个生成任务；新任务进来先自动 cancel 旧的
4. `src/nexus_ai/services/chat/repository.py`：内存仓库兜底
   （Agent 02 的 SQLite 仓库就绪后由工厂切换）
5. `tests/services/chat/**`：用本地假 SSE 服务器（线程起一个
   http.server）测：流式回调顺序、取消收敛、超时重试、历史落库

## 文件所有权（只能改这些）
- `src/nexus_ai/services/chat/**`、`tests/services/chat/**`

## 并行协作约定
- Agent 05 负责 Provider 连接管理；你只消费「一个可直接发请求的客户端函数」。
  若 `src/nexus_ai/services/providers/` 尚不存在，用你自己的 client；
  联调时由 Agent 08 决定用谁（建议最终用 A05 的，因为它带配置）。
- 依赖 CharacterService 取 persona：经参数注入或 `try import`，不得反向依赖。

## 验收标准
1. `pytest tests/services/chat` 全通过（含真 SSE 流测试）
2. `isinstance(obj, ChatService)` 通过
3. 取消延迟 < 200ms；on_chunk 间隔无 UI 感知卡顿（你的线程不受 GIL 阻塞 GUI 长时间）
4. 假服务器返回 401 时 on_error 收到含状态码的中文错误

## 交付
上述文件 + 验收输出说明。
