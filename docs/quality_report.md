# Nexus AI 质量报告（复核更新 · 2026-11-28）

> 审查方式：只读审查 + 独立可重复测试（`tests/audit`、`tests/perf`）。
> 本报告已按当前代码复核。聚焦回归：UI / integration / audit 共 135 passed；
> 历史性能测试 2 passed（1000 气泡 88.4ms）。完整测试曾有 qasync 析构异常，见下方仍待处理项。

## 汇总

| ID | 严重度 | 模块 | 摘要 |
| --- | --- | --- | --- |
| R-01 | 中 | runtime | registry.py 导入 UI 层 mocks，违反分层铁律例外条款 |
| R-02 | 高 | ui/widgets | ChatArea 全量 widget 渲染历史，1 万条消息不可用（量化证据） |
| R-03 | 低 | ui/viewmodels | MockChatService 正常完成路径回调引用滞留 |
| R-04 | 中 | ui/viewmodels | ChatViewModel 在回调线程直接读写共享状态（跨线程竞态窗口） |
| R-05 | 低 | ui/app | 版本号硬编码，破坏版本单源 |
| R-06 | 信息 | services | 数据类导入源不统一（interfaces vs core.models） |
| R-07 | 中 | runtime | 槽位降级为 Mock 对用户完全静默 |
| R-08 | 低 | ui/async_runner | _keepalive_runners 截断可能丢回调（同类竞态复发点） |
| R-09 | 信息 | perf | 冷启动基准口径说明（不含解释器/PySide6 导入） |

## 复核状态

R-01、R-02、R-03、R-04、R-07、R-08 已修复并由回归测试覆盖；R-05 当前代码已使用
`nexus_ai.__version__`，原记录过时。R-06 仍未完成：多个业务模块仍从
`ui.viewmodels.interfaces` 导入数据类或协议，应按模块逐步迁移至 `core.models`
（协议继续留在 UI 接口模块）。R-09 是基准口径说明，不是产品缺陷。

仍观察到 qasync 事件循环析构时偶发 `Signal source has been deleted`，且第三方
qasync 触发 Python 3.16 弃用警告；需升级到兼容版本或进一步隔离测试事件循环清理。

## 详情

### R-01 · runtime/registry.py 导入 UI mocks（中）

- 位置：`src/nexus_ai/runtime/registry.py:45-51`（`from nexus_ai.ui.viewmodels.mocks import ...`）
- 事实：包级铁律写明「业务层不得反向依赖 ui；唯一例外是
  `ui.viewmodels.interfaces`」。mocks.py 依赖 PySide6（QObject/QTimer），
  registry 经它把 Qt 拉进业务装配层。设计意图（Mock 兜底）合理，实现位置越界。
- 建议：将 Mock 兜底工厂迁移到中立模块（如 `nexus_ai/testing/mocks.py` 或
  由 UI 包反向注册），或改用 `nexus_ai.core.models` + 轻量占位实现。
- 自动化锁定：`tests/audit/test_contracts.py::test_business_layer_ui_import_exception_only`
  （strict xfail，修复后转 XPASS 须移除标记）。

### R-02 · ChatArea 历史渲染超线性，1 万条不可用（高）

- 位置：`src/nexus_ai/ui/widgets/chat_area.py:68-87`（load_history/add_message 逐条建 widget）
- 量化证据（offscreen，本机实测，命令见 tests/perf/test_history_loading.py）：
  - 500 条：1.35s；1000 条：3.2s（另一次 1.97s）；2000 条：10.9s —— 超线性；
  - 1 万条：进程被拖垮（外部终止），无法在预算内完成；
  - VM 纯数据路径 1 万条仅 17.8ms（tracemalloc 峰值 0.2MB），瓶颈确在 widget 层。
- 任务书目标「1 万条消息历史加载 < 500ms」当前**不达标**，差距 >40 倍。
- 疑因：每次 add_message 都触发容器布局重排 + 强制滚动到底，累计 O(n²)。
- 建议：虚拟化——仅渲染视口附近与最近 N 条气泡，向上滚动时懒加载；
  或改用 QTextDocument 富文本单一渲染面。修复后 strict xfail
  （`test_ui_render_1000_bubbles_under_500ms`）转 XPASS，需移除标记并重新校准。

### R-03 · MockChatService 回调引用滞留（低）

- 位置：`src/nexus_ai/ui/viewmodels/mocks.py:112-134`
- 事实：`_finish_callbacks[gen_id]` 仅在 `cancel_generation` 中 pop；
  正常完成路径（`_tick` 收尾）不清理，on_finished 闭包（引用 ViewModel）
  随完成次数累积。仅影响 Mock 长会话，不阻塞交付。
- 建议：`_tick` 完成分支同步 `self._finish_callbacks.pop(gen_id, None)`。
- 自动化锁定：`tests/audit/test_thread_and_resources.py::test_mock_chat_service_timer_released_on_finish`
  （断言 `_timers` 已释放；`_finish_callbacks` 滞留以注释记录）。

### R-04 · ChatViewModel 跨线程回调竞态窗口（中）

- 位置：`src/nexus_ai/ui/viewmodels/chat_vm.py:138-160`（_on_finished/_on_error）
- 事实：interfaces.py 线程契约声明「on_xxx 回调可能来自任意线程」。
  Qt 信号 emit 是线程安全的（跨线程自动排队），但 `_on_finished` 在回调
  线程直接修改 `self._streaming_msg` / `self.messages` / `self.is_generating`
  等 Python 状态——单字段赋值在 GIL 下近似原子，但「读-改-写」复合序列
  （如 `_streaming_msg.content = ...; streaming=False; _streaming_msg=None`）
  与 GUI 线程并发时存在竞态窗口。当前 Mock 全部在 GUI 线程回调（QTimer），
  测试无法暴露；接入真实 Provider 后台线程回调后风险实际存在。
- 建议：回调线程只 emit 信号，把状态修改放进 GUI 线程的槽函数；
  或对共享状态加锁并文档化。
- 已验证安全项：ChatViewModel.destroyed 取消钩子、RuntimeError 捕获、
  AsyncRunner 信号 marshal（见 tests/audit 运行时用例）均正确。

### R-05 · app.py 版本号硬编码（低）

- 位置：`src/nexus_ai/ui/app.py:45`（`setApplicationVersion("0.1.0")`）
- 事实：版本单源在 `nexus_ai/__init__.py.__version__`；打包 spec 已从单源
  读取，但应用内版本字符串独立硬编码，未来必然漂移。
- 建议：`from nexus_ai import __version__; app.setApplicationVersion(__version__)`。

### R-06 · 业务层数据类导入源不统一（信息）

- 位置：`services/chat/engine.py:12`、`services/chat/repository.py:12`、
  `services/chat/service.py:43`、`services/providers/*.py` 等
  从 `ui.viewmodels.interfaces` 导入数据类，而 `services/characters/*`
  从 `core.models` 导入。
- 事实：两份定义由 `tests/audit` 锁定逐字段同构，运行时可互换；但
  core/models 模块声明「业务层统一从 core.models 导入」，现状一半一半。
- 建议：统一改为 `nexus_ai.core.models`（interfaces 数据类仅 UI 层使用）。

### R-07 · 槽位降级静默无提示（中）

- 位置：`src/nexus_ai/runtime/registry.py:143-193`（探测失败降级 Mock 不抛出）
- 事实：SlotReport.detail 记录了降级原因，但 UI 未消费该信息——真实服务
  构造失败时用户会看到演示数据而无任何警示，可能被误认为功能正常。
- 建议：主窗口启动后读取 `ServiceRegistry.reports`，对 source=mock 的槽位
  在状态栏/通知区显示「XX 服务未接入（Mock 兜底）」。

### R-08 · AsyncRunner keepalive 截断丢回调风险（低）

- 位置：`src/nexus_ai/ui/async_runner.py:104-106`
- 事实：`schedule_coro` 回退路径的 runner 缓存超过 64 个时 `del [:32]`，
  若被删 runner 仍有 pending 任务，Python 包装被 GC 后回调静默丢失
  （与 Agent 09 已修复的 QThreadPool 竞态同类）。回退路径触发频率低，风险小。
- 建议：完成回调后移除（而非按数量截断），或删除前检查 `_pending` 为空。

### R-09 · 冷启动基准口径（信息）

- `tests/perf/test_cold_start.py` 口径为「QApplication→主窗口可用」，
  不含解释器与 PySide6 模块导入时间；实测中位数 0.028s（预算 2s）。
  打包产物整包启动由 `tools/build_release.py` 冒烟（进程存活验证）覆盖，
  无量化断言；如需量化可后续在冒烟中加入窗口句柄探测计时。

## 资源关闭路径审查结论（无问题项）

- `InMemoryChatRepository`：RLock 保护，dict 操作收敛，无句柄泄漏。
- `MockProviderService.test_connection`：worker 为 daemon 线程 + Event 取消，
  `cancel_test` 置位后线程自然退出；`Thread(daemon=True)` 契约由静态审计锁定。
- `MockVoiceService/MockChatService` 定时器：cancel/stop 路径 stop()；
  带 parent 的单发定时器（settings_page）随宿主销毁。
- `JsonFileBackend`：文件按操作打开关闭，进程锁上下文管理。
- 静态扫描规则：线程必须显式 daemon、模块顶层禁止创建 QTimer/QApplication、
  裸 QTimer 必须有 stop 路径 —— 全部通过。

## 2026-11-29 复核补充

本节覆盖上一轮 UI/语音改动后的复核，优先级高于本报告上方的历史摘要：

- **已修复：群聊停止生成。** 输入栏停止按钮现在按活动会话路由；群聊取消会中止当前服务 generation，并把半截消息标记为已取消，不会再自动启动下一位成员。
- **已补齐：群聊管理。** 群聊右键菜单支持编辑名称/成员与删除。数据从注册表式 QSettings 单值迁移到应用数据目录下的 `group_chats.json`，使用临时文件 + 原子替换保存。
- **已修复：VoiceDesign 选择标记丢失。** 已登记音色 ID 与自由文本描述分别跟踪；编辑已保存的声音描述不会再被误认成登记音色。业务请求显式选择 `qwen3-tts-voicedesign`。
- **已补齐群聊 / VoiceDesign 回归用例。** 相关新增覆盖位于 `tests/ui/test_group_chat.py` 与 `tests/voice/test_model_tts.py`。
- **已修复 R-06 的主要导入点。** chat、provider 业务模块的数据类型改从 `core.models` 导入；协议仍从 `ui.viewmodels.interfaces` 导入。该目录目前只保留协议导入。
- **已扩展 Mock 降级提示。** 启动状态栏现在列出所有 UI Mock 槽位，不只模型服务和聊天。
- **仍待处理：qasync 析构告警。** 这是低优先级、退出时偶发的第三方事件循环析构异常；本次没有改动 qasync 生命周期，需单独在目标 Python/qasync 版本上复现并修复。
- **R-02 状态补充：** `ChatArea` 现在只渲染最近 40 条，向上滚动时分块加载；旧的「全量 widget 渲染」描述与历史量化数据不代表当前实现，仍应在目标机器重新跑 1 万条基准。
- **R-07 状态补充：** 主窗口已经会列出所有 UI Mock 槽位；语音服务内部降级到无声播放后端属于另一类能力降级，仍应给出可见提示。
- **本轮新修复：** 群聊停止控制、群聊编辑/删除、数据目录 JSON 原子保存和旧 QSettings 数据迁移；角色声音描述保留 VoiceDesign 标记并显式选择设计模型。

## 2026-11-29 复核补充（启动阻塞第二轮）

- **继续消除启动期主线程同步探测。** 输入栏内嵌的 `VoicePanel` 原先在构造期同步调用
  `VoiceService.availability()`（ASR 后端探测 + 麦克风设备枚举），聊天页还没显示就先卡住。
  现已改为后台 daemon 线程探测，`QTimer`(120ms) 轮询回写按钮状态；构造返回时麦克风按钮
  先置为禁用（"检测中"），探测结束后再按结果启用/禁用。回写路径包了 `RuntimeError` 保护，
  页面销毁后不再回写已删控件。回归用例：`tests/ui/test_chat_page.py::test_voice_panel_probe_is_async_not_blocking`
  （断言探测在后台线程、不在 GUI 线程，回写后按钮启用）。
- **本轮启动路径异步化汇总：** 设备自检对话框与快速导航面板改为按需懒加载（构造期不再提前
  实例化顶层 QDialog）；设置页 TTS 可用性探测、音色列表拉取，主窗口语音能力日志探测，以及
  输入栏语音输入可用性探测，全部移出 GUI 线程。冷启动基准中位数仍在 2s 预算内。
- **修复集成冒烟用例的隔离夹具。** `tests/integration/test_smoke.py` 的
  `isolated_real_modules` 原先用 `sys.modules[name] = None` 封掉真实服务**父包**，
  而界面层导入时会解析 `nexus_ai.services.voice.realtime` 这类子模块，导致建窗口阶段
  直接 `ModuleNotFoundError`（两个冒烟用例长期失败）。改为只拦截 registry 的探测式导入
  （`importlib.import_module`）：基线已加载的真实模块视为"未交付"，用例自行注入的替身
  模块仍放行。冒烟 4 passed，集成层 42 passed。
- **R-09（新发现，已修复）：气泡内部控件在"成为子控件之前"被 show，闪出一堆顶层窗口。**
  真实现象：启动/切换角色时屏幕上连续冒出十几个小窗（标题 "Nexus AI"，约 256x192），
  主窗口稳定后它们才陆续消失。根因在 `ui/widgets/message_bubble.py`：
  `_text = QTextEdit()`、`_thinking = QTextEdit()`、`_thinking_tag = QLabel(...)` 都是
  **无父控件**创建，随后在 `addWidget()` **之前**调用 `setVisible(True)`（`_text`）或
  `setVisible(self._has_thinking)`（思考标签）。Qt 对无父控件调 `setVisible(True)` 等价于
  `show()`，会把它变成独立顶层窗口——每渲染一条历史消息就闪一个。
  修复：三个控件创建时直接挂到 `self.bubble` 上，并把 `setVisible()` 全部挪到
  `bubble_layout.addWidget()` 之后（先有父控件再设可见性）。外部 Win32 观测确认：修复前
  同进程反复创建/销毁 40+ 个 272x231 顶层窗口，修复后只剩主窗口（1456x939）。
  回归用例：`tests/ui/test_message_bubble_layout.py::test_bubble_never_creates_toplevel_windows`。
- **排查方法沉淀（供后续复用）：** 启动期"闪窗"不能用离屏平台复现（`offscreen` 没有原生窗口），
  必须真实平台 + 两种观测：(1) 外部 `EnumWindows` 轮询记录新窗口的类名/标题/尺寸；
  (2) 在进程内给 `QApplication` 装事件过滤器，捕获 `QEvent.Show` 并打印调用栈，
  可直接定位到具体构造语句。
- **R-10（新发现，已修复）：角色资料面板页签栏"白底浅字"，看起来是一条白色空条。**
  `QTabWidget#profileSections` 的 pane 与 `QScrollArea#profileBody` 早已压成面板底色，
  但**页签栏 `QTabBar` 本身没有样式**：Fusion 风格给它 `#f0f0f0` 浅底，全局文字色是
  `#F3EFF8` 近白，于是"白底白字"，用户只能看到一块白色横条（页签文字几乎不可辨）。
  修复：在 `ui/theme.py` 补 `QTabWidget#profileSections QTabBar` 规则——透明底、
  未选中页签用 `TEXT_MUTED`、选中页签用 `TEXT` + 品牌色下划线；浅色主题同步压深文字。
  回归用例：`tests/ui/test_character_info_panel.py::test_profile_tabbar_is_not_white_strip`
  （实际 `grab()` 页签栏，断言平均亮度 < 120，白条会立刻失败）。

## 2026-11-29 功能补充（分段回复 + 角色主动开口）

- **分段回复（默认开启，设置可关）。** 纯函数 `ui/viewmodels/reply_segments.py:split_reply()`
  先把长回复按空行/句末标点切句，再贪心装进 ≤170 字的段、最多 4 段（短回复不拆）。
  `ChatViewModel._apply_finished` 把流式气泡截成首段，其余分段由 `QTimer` 每 320ms 依次
  以独立气泡"连发"（切角色/清空历史会作废旧任务）。持久化复用 `record_voice_message`
  （首段 update、后段 append），重开历史仍是多条；Mock 服务无该方法时只做界面分段。
- **角色主动消息（默认关闭，带开关与参数）。** 新增 `services/proactive/ProactiveService`：
  30 秒一轮巡检（注入时钟/时间，可直接 `tick()` 单测）。规则：沉默 ≥ `idle_minutes`(45)
  主动发第 1 条；之后每 `followup_minutes`(12) 追问 1 条，最多 `max_nudges`(2) 条；
  用户一回话立即重置追问链；受 `max_per_day`(3) 与免打扰时段（支持跨零点）约束；
  生成失败退避 5 分钟，绝不空转刷屏。
- **"没回就自己想想"。** `ChatServiceImpl.generate_unsolicited(attempt>=2)` 先跑一次
  短反思（max_tokens ≤160，结论写入 `ChatMessage.thinking`），再按"关心/轻松/收敛"的语气
  换一句追问；提示词里明确禁止质问、抱怨与"你怎么不回我"。
- **接线与呈现。** 主窗口创建服务并用 Qt 信号桥接回主线程；设置开关即时 start/stop；
  用户发送消息（`ChatPage.user_message_sent`）通知服务重置计时；主动消息到达时，
  当前会话直接上屏，非当前会话在侧栏角色名旁点亮未读小圆点（选中即清零）。
  `ChatServiceImpl.send_message` 同步记录用户活动时间，作为"沉默"判据。
- **设置页新增"角色表现"分组：** 分段回复开关；主动消息开关、沉默阈值、追问间隔、
  追问条数、每日上限、免打扰时段（关开关时参数置灰，格式非法不写入）。
- **测试：** 新增 `tests/services/test_proactive.py`(11)、`tests/services/test_chat_unsolicited.py`(3)、
  `tests/ui/test_reply_segments.py`(6)、`tests/ui/test_segment_reply_flow.py`(4)、
  `tests/ui/test_proactive_wiring.py`(3)。全量 UI 123 passed；非 UI 444 passed / 3 skipped。
- **测试基建修正：** `tests/ui/conftest.py` 新增 autouse 夹具，用例结束统一销毁遗留顶层窗口。
  此前整个 `tests/ui` 连跑时，前序用例没回收的对话框会让"启动期不该出现顶层窗口"误报。

## 2026-11-29 复核补充（复读 / 无限思考）

用户可感知症状：回复里反复出现同一段内容；打开深度思考后"一直想、一直重复"。
根因与处理如下：

- **思考通道吞正文（"同一段话重复两遍"的直接原因）。**
  `client.py:ThinkingFilter.feed_split()` 遇到开标签时，把"开标签之后本次分片的全部内容"
  整体塞进 `thought`，于是 `思考</think>正文` 同片到达时，正文既进了思考气泡、又正常显示一遍。
  修复：思考内容严格截到结束标签为止（`thought.append(data[:pos])`）。
- **没有任何复读检测 / 截断。** 旧实现逐 delta 转发，模型进入退化采样后会一直吐到
  `max_tokens` 用完（正文与思考两条通道都是）。新增 `client.py:RepetitionGuard`：
  4~240 字为周期，"同一段连续 3 次"（<10 字要求 4 次、≥96 字段落 2 次）即判为复读，
  立即中止流并把消息截断到重复开头之前；正文/思考各一个检测器，可关（`chat.anti_repeat`）。
- **思考没有上限、整条流没有上限。** `StreamOptions.total_timeout` 过去恒为 `None`，
  深度思考还把 `max_tokens` 翻倍到 32768。现在：`chat.thinking_timeout`（默认 60 秒）
  只管思考阶段——只想不答超时就中止，并由既有 `reasoning_effort="none"` 重试路径直接作答；
  `chat.reply_timeout`（默认 300 秒）兜住整条流。
- **结束时以最终内容重绘气泡。** `ChatViewModel._apply_finished` 过去只在分段 >1 时重绘，
  截断后的正文与思考无法纠正已上屏的重复尾巴。现在生成结束**无条件**按服务端最终
  content/thinking 重绘（新增 `message_thinking_changed` 信号与 `MessageBubble.set_thinking`）。
- **回归用例：** `tests/services/chat/test_stream_client.py`（思考截断、复读检测、正文/思考
  复读中止、思考超时、开关关闭）、`tests/services/chat/test_service.py`（复读只保留首段并落库、
  思考复读后关推理作答）。除 voice/perf 的全量回归通过；`test_linked_image_directory_not_followed`
  仍因当前环境无符号链接权限失败（WinError 6，环境问题，与本轮无关）。

