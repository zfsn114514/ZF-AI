# ZF AI 桌面 UI

现在的桌面界面是 **Qt WebEngine 壳 + 本地网页界面**：

```
main.py  →  WebChatServer(127.0.0.1:8777)  →  WebShellWindow  →  http://127.0.0.1:8777/app
```

* `app.py` —— 仅负责 `create_application()`（QApplication 组装）。
* `web_window.py` —— `WebShellWindow`：QWebEngineView 承载新界面，1440×900。
* 页面本体在 `src/nexus_ai/assets/app/`（`index.html` + `css/` + `js/` + `js/views/`），
  后端接口在 `src/nexus_ai/services/webchat/`（`server.py` / `api_v2.py`）。
* 手机端网页聊天在 `src/nexus_ai/assets/webchat/`，同样依赖这套服务端接口。

## 启动

```bash
python main.py                      # 正常启动（新界面）
python main.py --serve-web          # 只起服务，浏览器打开 http://127.0.0.1:8777/app
python main.py --mock               # 全 Mock 服务，前端调试用
python main.py --smoke-exit 3       # 启动 3 秒后自动退出（冒烟）
```

## 保留了哪两样旧模块

`ui/main_window.py`、`ui/theme.py`、`ui/pages/`、`ui/widgets/`、`ui/dialogs/`、
`ui/async_runner.py`、经典 ViewModel 以及对应的 `tests/ui` 已经移除。剩下的：

* `ui/viewmodels/interfaces.py` —— Service 协议与数据类，服务层/运行时依赖它。
* `ui/viewmodels/mocks.py` —— `--mock` 与打包冒烟使用的内存 Mock 服务
  （`bootstrap.py`、`runtime/registry.py` 的兜底路径引用）。

包初始化不导入 Qt，后端 sidecar 只拿 `interfaces` 时不会拉起 PySide6。

## 前端能力入口

| 能力 | 前端 | 后端 |
|---|---|---|
| 聊天流式 | `js/views/chat.js` | `/api/v2/chat/*` |
| 输入栏听写 | `chat.js` + `/api/v2/dictate` | `services/webchat/dictation_bridge.py` |
| 旁白渲染 | `js/narration.js`（与 Python 端规则一致） | `services/chat/reply_segments.py` |
| 气泡朗读 | 气泡 ops「朗读」+ `/api/v2/tts` | `DictationBridge.speak_text()` |

修改前端后无需重启 Python 进程（静态文件按请求读取）；修改后端需重启。
