# ZF AI 桌面 UI（Agent 09 交付）

PySide6 + Qt Widgets 实现的 Windows 桌面界面，深色主题，支持流式输出展示。

## 快速预览（无需业务代码）

```bash
PYTHONPATH=src python -m nexus_ai.ui.app        # 使用内置 Mock 服务
PYTHONPATH=src python tests/ui/manual_screenshot.py   # 生成界面截图到 screenshots/
python -m pytest tests/ui                        # 运行 37 项 UI 测试
```

## 主控接入方式（UI 启动入口需求）

`main.py` / `bootstrap.py` 只需：

```python
from nexus_ai.ui import create_main_window
window = create_main_window(services=real_services)  # 不传则使用 Mock 兜底
window.show()
```

**不传 `services` 时全部槽位使用 Mock 实现，仅用于开发预览。**

## 向主控提出的接口需求（Service 协议）

完整定义见 `src/nexus_ai/ui/viewmodels/interfaces.py`。要点：

| 协议 | 方法 | 线程契约 |
|---|---|---|
| `CharacterService` | list/get/save/delete_character | 慢操作应在自有线程执行 |
| `ChatService` | get_history / send_message(回调流式) / cancel_generation / **clear_history**（V0.2 新增，可选） | `on_chunk/on_finished/on_error` 可来自任意线程 |
| `ProviderService` | get_status / subscribe_status / list/save / test_connection / cancel_test | 状态与测试结果经回调推送 |
| `SettingsService` | get / set（键值） | — |
| `VoiceService` | is_available / start_listening / stop_listening | 识别结果经回调推送 |

* 所有回调由 UI 侧 ViewModel 通过 Qt 信号 marshal 回 GUI 线程，业务方无需关心线程。
* UI 不执行 SQL、不直接调模型 HTTP API、不在按钮回调里做耗时任务——这些能力
  一律通过上述协议。
* **数据结构**：`Character`、`ChatMessage`、`ProviderConfig`、`ConnectionTestResult`、
  `ProviderStatus`（均为 dataclass），字段变更需与 UI 侧同步。
  **V0.2 起 UI 优先从共享源 `nexus_ai.core.models`（Agent 01）导入这些数据类**；
  core 未就绪时使用本模块内的同构回退定义（`CORE_MODELS_READY` 标识当前来源）。
  请 Agent 01 保证 `core.models` 中这五个类的字段与本文件回退定义一致。

## 接口需求清单（待业务侧确认）

1. **`ChatService.clear_history(character_id)`**（已写入协议）——「清空对话」按钮
   将联动删除持久化历史。业务侧未实现时 UI 以 `hasattr` 探测降级为仅清界面，
   不会崩溃；实现后建议在删除时同步终止该角色进行中的生成。
2. **`nexus_ai.core.models`**（Agent 01）——UI 会按上文自动切换共享数据类。
3. **`nexus_ai.services.registry.build_services() -> Services`**（Agent 08）——
   UI 测试夹具按此入口探测真实服务：就绪时自动跑联调回归，未就绪自动跳过。
   若实际入口签名不同，请同步更新 `tests/ui/conftest.py::_probe_real_services`。

## 目录结构

```
src/nexus_ai/ui/
├── app.py               # QApplication 组装 / create_main_window / run_app
├── main_window.py       # 主窗口：左侧导航 + 页面栈（含未来扩展占位）
├── theme.py             # 深色主题调色板 + 全局 QSS
├── async_runner.py      # AsyncRunner（线程池→GUI 线程回调）、schedule_coro（qasync 兼容）
├── viewmodels/          # 接口契约 + ViewModel（信号枢纽）+ Mock 实现
├── widgets/             # Avatar / MessageBubble(流式+自适应) / ChatArea / StatusPill / VoicePanel
├── pages/               # ChatPage(侧栏+聊天+输入+信息面板) / SettingsPage
└── dialogs/             # CharacterEditorDialog / ProviderConfigDialog(含连接测试)
```

## V0.1 已实现

1. 主窗口 + 导航（对话 / 设置；记忆管理、角色日记、关系图谱、生活时间线、
   性能监控、人格调试器为禁用占位，布局空间已预留）
2. 角色侧边栏：加载 / 空 / 错误三态，列表切换，新建入口
3. 聊天区：气泡流式渲染、自动跟随滚动、空状态、超长无空格文本不破坏布局
4. 输入栏：Enter 发送 / Shift+Enter 换行、发送/停止按钮随生成状态切换
5. 角色信息面板 + 角色创建/编辑对话框（异步保存，校验、错误态）
6. Provider 配置对话框 + 连接测试（loading/成功/失败/取消四态，测试期间 UI 可交互）
7. 语音控制区（麦克风开关、聆听状态、识别文本回填输入框）
8. 基础设置页（外观/生成参数/语音/关于，改动自动保存）

## V0.2 新增（本期深化）

1. **错误重试路径**：失败后错误横幅按类型分流——网络类错误显示「↻ 重试」
   （重发并自动清理失败占位气泡，不产生重复用户消息）；配置类错误
   （401/密钥/模型无效等）显示「⚙ 打开 Provider 配置」引导修正。
2. **清空对话业务联动**：探测业务侧 `clear_history`，有则异步联动删除持久化
   历史，无则仅清界面。
3. **Provider 状态药丸增强**：error 态可点击直达 Provider 配置对话框；
   connecting 态显示 QTimer 驱动的旋转字符动画。
4. **数据类共享源兼容**：core.models 就绪即自动切换，未就绪回退本地定义。
5. **双夹具测试**：`window`（Mock）/ `window_real`（真实服务，未就绪自动 skip）。
6. 测试规模 27 → 37 项，全部通过。

## 已知边界

* TTS 自动朗读为占位。
* 错误分类为关键词启发式；业务侧若能提供结构化错误码可进一步精确。

