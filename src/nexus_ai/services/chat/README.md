# 聊天引擎与流式生成（Agent 04 交付说明）

## 文件清单（全部位于本 Agent 所有权范围内）

| 文件 | 职责 |
| --- | --- |
| `src/nexus_ai/services/chat/engine.py` | system prompt 拼装 + 上下文窗口截断（纯逻辑，无 I/O） |
| `src/nexus_ai/services/chat/client.py` | OpenAI 兼容 SSE 流式客户端 |
| `src/nexus_ai/services/chat/service.py` | `ChatServiceImpl`（实现 UI 侧 `ChatService` 协议） |
| `src/nexus_ai/services/chat/repository.py` | `ChatRepository` 协议 + `InMemoryChatRepository` 兜底 |
| `src/nexus_ai/services/chat/compaction.py` | 较早对话 → 摘要的纯逻辑（分批、提示词、清洗、注入小节） |
| `tests/services/chat/fake_server.py` | 线程内 http.server 假 SSE 服务器 |
| `tests/services/chat/test_*.py` | 24 个测试 |

## 线程契约（与接口一致）

* `send_message` **立即返回** `generation_id`，生成在 daemon 后台线程执行；
* `on_chunk` / `on_finished` / `on_error` 可从后台线程回调（UI 侧 marshal）；
* 正常结束 **或取消**：assistant 消息落库（`streaming=False`）+ `on_finished` **恰好一次**；
* 失败：`on_error`（中文可读，含状态码）一次，**不落库半截消息**——assistant 占位被移除，用户消息保留，便于重发（这是任务书中「落库 or error 字段」二选一的明确选择）；
* `on_error` 之后不再有任何回调（符合协议注释）。

## 提示词拼装（人格由数据驱动）

`build_chat_payload_messages(character, history, text)` 产出：

1. `system`：角色名 + persona（含"不要跳出角色"约束），可选 scene / extra_instructions；
2. `system` 注记：greeting（一次性上下文，不写持久历史）；
3. 截断后的 history（`truncate_history`：system 无条件保留 + 最近 N 轮 + 字符预算 + 保证首条非 system 为 user）；
4. 最终 user 消息。

引擎**不硬编码任何人格内容**；persona 缺失时退化为中性提示。

## 上下文压缩（长对话不失忆）

`engine.truncate_history` 仍按 `max_rounds` / `max_chars` 截断，只保证单次请求不超限；
更早的对话由 `compaction.py` + `ChatServiceImpl` 转成可持久化的摘要：

1. 回复结束后做一次廉价长度预检，只有未压缩历史超过阈值才启动 daemon 线程；
2. 后台等 1 秒再压缩，避开记忆提取 / 关系更新同时打满本地模型；
3. `plan_compaction` 跳过已覆盖消息、保留最近 `keep_rounds` 轮原文，超长历史按
   `input_chars` 从最早处分批，剩余留到下次；
4. 摘要请求走当前角色模型（非流式、低温、关闭深度思考），要求按「用户档案 /
   约定与承诺 / 未解决 / 关系近况 / 其他细节」输出，并合并旧摘要、以新对话纠正冲突；
5. 摘要注入 system prompt 时明确标注为「背景资料，不是用户的新发言」，同时裁掉
   覆盖点之前的原文；`clear_history` 一并清摘要。

设置键：`chat.context_compress`（默认开）、`chat.context_compact_chars`（12000）、
`chat.context_keep_rounds`（6）、`chat.context_summary_chars`（1200）。
持久化表 `chat_context_summaries(character_id PRIMARY KEY, summary, covered_message_id,
covered_count, updated_at)` 由 `SqliteChatRepositoryAdapter` 首次使用时懒建，不新增迁移版本；
无数据库连接时降级到进程内 `_summary_cache`。压缩失败只记日志，绝不影响聊天。

## HTTP 客户端选型：httpx

* 连接超时（connect=10s）与读取超时（read=30s，覆盖首字节与流中间隔）原生分离；
* `stream()` + `iter_lines()` 增量解析 `data: {...choices[0].delta.content}`，`[DONE]` 收尾；
* **主动取消**：service 传入 `threading.Event`，client 启动 watcher 线程（50ms 轮询），
  事件触发即 `response.close()` 强制断开 socket → 阻塞中的读取立即抛错 → 收敛为取消。
  实测取消延迟 ≈ 50–100ms（验收 < 200ms）；
* 重试：仅对连接类 `TransportError` 重试 1 次；HTTP 4xx/5xx 与取消不重试；
* 错误映射：401/403/404/429/5xx 均有中文信息并携带状态码。

## 同角色单任务

`send_message` 对同一 `character_id` 自动取消旧任务（旧任务收敛为
`on_finished`，内容为已生成的部分），随后启动新任务。

## 依赖注入点（联调约定）

* `character_provider: Callable[[str], Character | None]` —— 由角色模块适配注入（不反向依赖）；
* `ChatRequestDefaults(base_url, api_key, model_id, ...)` —— Agent 08 联调时由
  Provider 配置驱动填充；建议最终换用 Agent 05 的 client（带配置管理），
  本模块 `stream_chat` 的签名可直接替换。

## 验收结果

```
python -m pytest tests/services/chat -q   → 24 passed
python -m pytest tests/services      -q   → 155 passed
```

覆盖：流式回调顺序、完整落库、取消收敛（<200ms、半截内容保留、`error="已取消"`）、
401 中文错误、首字节超时、连接重试、同角色自动取消旧任务、取消后不重复回调、
persona 注入、`clear_history`、`isinstance(svc, ChatService) == True`。

## 已知协作问题（非本模块所有权，需转交对应 Agent）

1. `tests/voice/` 与 `tests/services/settings/` 缺少 `__init__.py`，
   其 `test_service.py` 与其他目录顶层重名 → 全量 `pytest tests` 收集报错
   （`tests/services/chat`、`tests/services` 单独/合跑均正常）。
2. `tests/voice/test_service.py::test_stop_returns_within_100ms_and_delivers_final`
   失败（Agent 06 语音模块，与本模块无关）。
3. 全量含 UI 测试时 qasync teardown 报 `RuntimeError: Signal source has been deleted`
   （UI 侧退出清理问题，Agent 09 域）。
