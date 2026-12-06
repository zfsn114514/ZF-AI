# ZF AI

Windows 桌面 AI 角色交互软件：多角色聊天、**AI 群聊**、角色人格与模型绑定、**实时语音对话**、
长期记忆与虚拟生活模拟。

当前版本 **v0.5.3**：界面层与业务层均已打通，**11 个服务槽位全部真实接入**
（无 Mock 兜底），7 个新界面页面全部可用，并通过端到端验收（数据跨重启存活 /
记忆进入 prompt / 退出无残留）。缺任何业务模块时仍可正常启动（Mock 兜底）。

界面导航：对话 · 角色 · **实时语音** · 日记 · 记忆 · 时间线 · 设置（Tauri 新界面）；经典界面另有人格调试器、关系等页面。

## 下载与更新

- GitHub 仓库：<https://github.com/zfsn114514/ZF-AI>
- 最新安装包：<https://github.com/zfsn114514/ZF-AI/releases/latest>
- 安装后打开「设置」，顶部有 **ZF AI 更新** 卡片：点「检查更新」会读取 GitHub Release 列表，只挑**桌面版**发布（跳过 `android-*` 这类安卓版）；有新版本时直接显示版本号与下载按钮。
- 更新检查只负责发现版本并打开下载页，不会在应用运行时静默替换安装包。
- 桌面端与安卓端成套发版、互不干扰：桌面 tag 用 `v0.x.y`（资产 `.exe`），安卓 tag 必须含 `android`（资产 `.apk`）。桌面端永远不会推荐 APK，安卓端也不会推荐 EXE。

## 快速开始

### 1. 接上你自己的大模型

软件**启动时自动探测本机模型服务**（LM Studio / Ollama / llama.cpp / 任意
OpenAI 兼容端点），探测到就自动写好一条启用中的 Provider 配置，不用手填地址与模型 ID。

| 场景 | 做法 |
|------|------|
| 本地模型 | 启动你的模型服务（LM Studio 默认 `http://127.0.0.1:1234/v1`，Ollama 默认 `http://127.0.0.1:11434/v1`），软件会自动认出来 |
| 桌面端应用换了端口 | 也会被认出来——探测会扫描本机所有回环监听端口，用 OpenAI 兼容的 `/models` 响应形状确认"这确实是个模型服务" |
| 云端 API（新界面） | 设置 →「模型服务」→ 右上「新建」→ 填地址 / API Key → 点「扫描模型」从列表里选 → 「测试连接」→ 「保存」 |
| 云端 API（经典界面） | 聊天页右上「⚙ 模型服务」→ 同一套表单（新建 / 扫描 / 测试 / 保存） |
| 之前配的服务已经没跑 | 启动时**自愈**：只改"指向本机且已经连不上"的地址，云端 Provider 永不被覆盖 |

「模型服务」面板里可以直接启用/停用、编辑、删除每一条配置；编辑时 API Key
留空表示"不修改"，不会把已保存的密钥清掉。同一时间以第一条启用的配置为准。

**扫描模型**：填完接口地址后，点「默认模型」右侧的「扫描模型」（地址填完失焦也会自动扫一次），
软件会真的请求该地址的 `/models` 并把返回的模型填进下拉框——显示的是服务端**实际有**的模型，
不是猜的。命令行同样可用：

```bash
ZFAI.exe --list-models "http://127.0.0.1:11434/v1"
```

### 2. 跑起来

```bash
# 推荐：可编辑安装（含开发依赖）
python -m pip install -e ".[dev]"

# 需要 HTTP（Provider 探活 / 流式聊天）
python -m pip install -e ".[http]"

# 语音输入 / 朗读（可选，含 Streaming Paraformer）
python -m pip install -e ".[voice]"

python main.py        # 唯一界面：Tauri/内嵌浏览器新界面
```

或者直接用打包产物：`dist\ZF-AI-<版本>\ZFAI.exe`，或 Tauri 安装包
`src-tauri\target\release\bundle\nsis\ZF AI_0.5.4_x64-setup.exe`
（安装包自带 Python 后端 sidecar，目标机器无需装 Python）。

### 3. 聊天、语音与图片

- **打字聊天**：左侧选角色 → 输入框回车发送。
- **群聊**：左侧「＋」→ 选两位及以上 AI → 创建群聊。群里的每个角色都会看到所有消息，
  但由模型自己判断要不要接话（不是固定轮流），也可以互相接话；`@名字` 可以点名让谁先说，
  群里没人想接时会明确显示"这次没人接话"。桌面端与浏览器网页端（`/`）表现一致。
- **联网搜索**（设置 → 聊天 →「联网搜索」）：模型自己判断要不要查、查什么，
  服务层执行搜索并把结果作为上下文注入后再作答，回复里会带上来源。
  ⚠️ 需要**支持工具调用**的模型（Ollama：`qwen2.5:3b` 可用；
  **视觉模型不支持**，会明确提示"本次没有联网"而不是假装搜过）。
- **深度思考**（设置 → 聊天 →「深度思考」+「思考强度」）：先推理再作答，
  思考过程在气泡里可展开查看（`deepseek-heretic` / `sushi-coder` / Qwen3.5 等可用）。
  深度思考时 token 预算会自动翻倍，避免推理把正文预算吃光。
- **复读与无限思考有兜底**：正文或思考里开始"同一段连续重复"时自动中止并截断
  （设置项 `chat.anti_repeat`）；只想不答超过 `chat.thinking_timeout`（默认 60 秒）
  会中止思考、直接作答；整条生成另有 `chat.reply_timeout`（默认 300 秒）兜底。
- **自动朗读**（独立功能）：设置 → 语音交互 → 打开「自动朗读回复」，
  可调音色 / 语速 / 音量；给单个角色换声音：角色编辑对话框里设音色
  （**人物专属音色优先于全局默认**）。
- **实时语音对话**（另一个独立功能）：左侧「🎙 实时语音」→ 选好角色 →
  「▶ 开始语音对话」→ 直接对着麦克风说话，人物会听见并用声音回应；
  **人物说话时你可以随时插话打断**。语音球的大小随**真实麦克风电平**
  起伏，下方还有"正在识别：…"的实时字幕。
- **语音模式 / 识别模型**：设置 →「语音」→「语音模式」可选
  **Speech to Speech（连续通话，可插话）** 或 **轮流对话（一句一答，回复后再听）**；
  「语音识别模型」默认 **Streaming Paraformer Bilingual**（中英双语、流式），
  也可切回 Vosk 或 Faster Whisper。模型放在
  `%APPDATA%\NexusAI\cache\models\asr\sherpa-onnx-streaming-paraformer-bilingual-zh-en`，
  改完下一次开始语音对话生效。
- **模型不会互相挤占**：本地模型同一时刻只跑一个任务——实时语音在生成时，
  聊天窗口的消息会排队等待（而不是让机器同时加载两份权重把显存吃光）。
- **发图片给模型**：输入框左侧的「📎」选图（PNG/JPG/WEBP/GIF），
  附件会显示在输入框上方，随消息一起发给模型。
  ⚠️ 需要**支持视觉的模型**（Ollama：`ollama pull qwen2.5vl:3b`），
  用纯文本模型会明确提示"当前模型不支持图片"。

命令行自检（不开窗口，直接在**打包产物**上验收这两个能力）：

```bash
ZFAI.exe --ask "帮我查一下今天上海的天气，并说明信息来源。"
```

#### 接入自己的语音模型（TTS）

设置 → 语音交互 → **朗读引擎**选「模型服务」，填三项即可：

| 字段 | 示例 | 说明 |
|---|---|---|
| 语音服务地址 | `http://127.0.0.1:8890/v1` | 兼容 OpenAI 语音接口的根地址（**到 /v1 为止**） |
| 语音模型 | `tts-1` / `kokoro` / `tts` | 服务端登记的模型名 |
| API Key | 留空 | 本地服务一般不校验 |
| 本地服务启动命令 | `C:\AI\TTS\environment\Scripts\python.exe C:\AI\TTS\server.py --port 8890` | 可选：朗读时连不上，就由 ZF AI 在后台**无窗口**拉起它 |

点「🔌 检测服务」会真的发一次 HTTP 探活，成功时显示模型数与音色列表。
兼容 Kokoro-FastAPI、GPT-SoVITS-OpenAI-API、CosyVoice、openedai-speech、
OpenAI 官方接口等所有实现了 `POST /v1/audio/speech` 的服务；
音色名可以直接手输（`af_bella` / `zf_xiaoxiao` …），每个角色还能各自指定。

**本机已装好的 Qwen3-TTS**（`C:\AI\TTS`，Qwen3-TTS 12Hz）已经接好了：

- 服务端：`C:\AI\TTS\server.py`（OpenAI 兼容），一键启动 `C:\AI\TTS\start_server.bat`；
- 音色登记：`C:\AI\TTS\voices.json`（`baotao-clone` 克隆 / `baotao` 自然语言设计）；
- 设置已指向 `http://127.0.0.1:8890/v1`，并填好自动拉起命令——
  不用手动开服务，朗读时 Nexus 自己会把它拉起来。

命令行自检（不开窗口，直接把引擎 / 失败原因 / 耗时写出来）：

```bash
ZFAI.exe --check-tts "你好，这是语音自检。"
```

**注意**：播放层只解析 16bit WAV，请让服务端用 `response_format=wav`
（客户端默认就请求 wav）；如果模型只吐 MP3，会明确提示而不是静默无声。

## 环境要求

| 项 | 版本 |
| --- | --- |
| Python | 3.12+（本机验证 3.14.3） |
| 图形 | PySide6 6.12 |
| 异步 | qasync 0.28（Qt 事件循环即 asyncio 循环） |
| 测试 | pytest 8+ / pytest-qt 4.4+ |

## 目录结构

```
src/nexus_ai/
├── core/        # 数据类、路径、日志、图标、平台适配（只依赖标准库）
├── db/          # SQLite 持久层 + 迁移
├── services/    # 业务服务：角色 / 聊天 / Provider / 语音 / 记忆 / 关系 / 日记 / 模拟
├── runtime/     # 装配与生命周期（ServiceRegistry / wiring）
└── ui/          # 界面层（PySide6 + MVVM，业务层禁止反向依赖）
```

架构铁律见 `docs/architecture.md`。

## 构建与发布

```bash
# 1. 环境自检（Python / 依赖 / 字体 / 数据目录 / 图标 / 无模型权重混入）
python tools/check_env.py

# 2. 一键构建：测试门禁 → 图标 → PyInstaller onedir → 冒烟
python tools/build_release.py
```

- 版本单源：`src/nexus_ai/__init__.py` 的 `__version__`（spec 与 check_env 均从此读取）
- 打包排除：tests/docs/packaging 与未使用的 PySide6 大模块（WebEngine/Pdf/Multimedia 等）；
  **不含任何本地模型权重**
- 语音栈（`sounddevice` + `vosk` + `sherpa-onnx`）**进包**；`faster-whisper` 那条重装备选被排除
  （torch/ctranslate2/onnxruntime 近 800MB，Streaming Paraformer / Vosk 已覆盖中英与中文场景）

## 测试

```bash
python -m pytest -q
# 当前基线：954 passed / 3 skipped

# 只跑界面与联调
python -m pytest tests/ui tests/integration -q
```

- `tests/audit`：契约同构、协议签名、分层铁律、线程/资源静态与运行时审计
- `tests/voice`：识别/朗读/打断的真实链路联调（缺依赖时 skip 并给安装指引）
- `tests/ui`：界面行为与布局回归（气泡裁切、滚动跟随、人物同步…）

## 文档

| 文档 | 内容 |
|------|------|
| `docs/architecture.md` | 分层、依赖方向、线程契约 |
| `docs/integration_status.md` | 各槽位装配状态与联调验收结果 |
| `docs/quality_report.md` | 已知问题清单（R-01 ~ R-09） |
| `docs/release_notes.md` | 版本发布说明 |
| `docs/settings_schema.md` | 设置项清单 |
| `src/nexus_ai/services/*/README.md` | 各业务模块的技术说明 |







