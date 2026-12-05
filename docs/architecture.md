# Nexus AI 架构说明

> 维护者：Agent 01（工程骨架与核心类型）
> 适用范围：全体开发 Agent
> 接口契约（唯一事实源）：`src/nexus_ai/ui/viewmodels/interfaces.py`

本文回答三个问题：**代码放哪里**、**谁可以改哪里**、**一次启动/一次对话是怎样流动的**。
业务细节由各业务 Agent 在自己的模块文档中说明，本文不重复。

---

## 1. 总体形态

模块化单体（modular monolith）：单一进程、单一可执行入口，内部按层切分，
层间只通过**协议**（`Protocol`）与**数据类**通信。意图是：

- 启动与装配集中在一处（`main.py` + `bootstrap.py`），业务代码不感知彼此；
- 任何业务模块缺失时软件仍能启动（Mock 兜底），支撑 10 个 Agent 并行开发；
- 将来若要拆分某个服务到独立进程，只需替换工厂函数，UI 与入口无需改动。

```
                    ┌──────────────────────────────────────────┐
                    │  入口层  main.py / bootstrap.py (Agent 01)│
                    │  参数 → 环境 → QApplication → 装配 → 循环 │
                    └───────────────┬──────────────────────────┘
                                    │ 构造 Services(...) 注入
                    ┌───────────────▼──────────────────────────┐
                    │  界面层  nexus_ai.ui  (Agent 09)          │
                    │  widgets / pages / dialogs / viewmodels   │
                    │  【接口契约】viewmodels/interfaces.py     │
                    └───────────────┬──────────────────────────┘
                        仅通过 Protocol 调用（回调可来自任意线程）
      ┌─────────────────────────────┼─────────────────────────────┐
      │                             │                             │
┌─────▼──────────┐        ┌─────────▼──────────┐        ┌─────────▼─────────┐
│ services/*     │        │ runtime/ (Agent 08)│        │ core/ (Agent 01)  │
│ Agent 03~07    │        │ registry/lifecycle │        │ models/config/log │
└─────┬──────────┘        └─────────┬──────────┘        └───────────────────┘
      │    Repository 协议           │
┌─────▼──────────┐                   │
│ db/ (Agent 02) │◄──────────────────┘  装配探测
│ SQLite         │
└────────────────┘
```

### 依赖方向（不可逆）

| 允许 | 说明 |
| --- | --- |
| `ui` → `ui.viewmodels.interfaces` | UI 内部 |
| `services` / `runtime` / `db` → `core.models`、`ui.viewmodels.interfaces` | 业务层可以使用**契约**（纯数据类 + Protocol，无 Qt 代码） |
| `services` → `db` 的 **Repository 协议** | 不直接依赖 SQLite 实现，便于内存仓库测试 |

| 禁止 | 原因 |
| --- | --- |
| `core` → `ui` / `services` / `db` / `runtime` | core 必须是最底层（`tests/core/test_models.py` 有自动校验） |
| `db` / `services` / `runtime` → `nexus_ai.ui.*`（除 interfaces） | 界面层要能整体替换；反向依赖会让业务无法脱离 Qt 测试 |
| `ui` → `db` / `services` 的具体实现 | UI 只认协议；直接 import 会让 Mock 失效、UI 测试依赖真实数据库 |
| 任何模块 → `main.py` / `bootstrap.py` | 入口只做下行装配，不被任何模块反向调用 |

---

## 2. 目录结构与文件所有权

```
.
├── main.py                 # 进程入口（Agent 01）
├── bootstrap.py            # Services 装配 + 运行环境准备（Agent 01）
├── pyproject.toml          # 元数据/依赖/pytest 配置（Agent 01）
├── requirements.txt        # 与 pyproject 双写（Agent 01）
├── README.md               # 快速开始（Agent 01）
├── src/nexus_ai/
│   ├── __init__.py         # __version__ 单源（Agent 01）
│   ├── core/               # models.py / config.py / logging.py（Agent 01）
│   ├── ui/                 # 界面层（Agent 09，含唯一契约 interfaces.py）
│   ├── db/                 # SQLite 持久层（Agent 02）
│   ├── services/
│   │   ├── characters/     # Agent 03
│   │   ├── chat/           # Agent 04
│   │   ├── providers/      # Agent 05
│   │   ├── voice/          # Agent 06
│   │   └── settings/       # Agent 07
│   └── runtime/            # registry / lifecycle / qasync_loop（Agent 08）
├── tests/
│   ├── core/               # Agent 01
│   ├── ui/                 # Agent 09
│   ├── db/                 # Agent 02
│   ├── services/**         # Agent 03~07（目录名与被测模块对应）
│   ├── voice/              # Agent 06
│   ├── integration/        # Agent 08
│   ├── perf/ audit/        # Agent 10
├── tools/ packaging/       # Agent 10
└── docs/
    ├── agent_prompts/      # 任务书（只读）
    ├── architecture.md     # 本文（Agent 01）
    ├── settings_schema.md  # Agent 07
    ├── integration_status.md # Agent 08
    ├── quality_report.md / release_notes.md # Agent 10
```

### 所有权表（**只允许改自己那一格**）

| Agent | 可写路径 | 说明 |
| --- | --- | --- |
| 01 | `pyproject.toml`、`requirements.txt`、`main.py`、`bootstrap.py`、`README.md`、`src/nexus_ai/__init__.py`、`src/nexus_ai/core/**`、`tests/core/**`、`docs/**`（除 `agent_prompts/`） | 工程骨架、核心类型、启动装配 |
| 02 | `src/nexus_ai/db/**`、`tests/db/**` | Schema、迁移、Repository |
| 03 | `src/nexus_ai/services/characters/**`、`tests/services/characters/**` | 角色服务 |
| 04 | `src/nexus_ai/services/chat/**`、`tests/services/chat/**` | 聊天引擎与流式客户端 |
| 05 | `src/nexus_ai/services/providers/**`、`tests/services/providers/**` | Provider 探活与状态机 |
| 06 | `src/nexus_ai/services/voice/**`、`tests/voice/**` | 录音 / ASR / TTS 占位 |
| 07 | `src/nexus_ai/services/settings/**`、`tests/services/settings/**`、`docs/settings_schema.md` | 设置服务 |
| 08 | `src/nexus_ai/runtime/**`、`tests/integration/**`、`docs/integration_status.md` | 装配注册表与生命周期 |
| 09 | `src/nexus_ai/ui/**`、`tests/ui/**` | 界面层与**接口契约** |
| 10 | `tests/perf/**`、`tests/audit/**`、`tools/**`、`packaging/**`、`docs/quality_report.md`、`docs/release_notes.md` | 质量与打包 |

> 需要别人那格里的东西（加字段、加方法、加依赖）→ **提需求，不要自己动手**。
> 跨格冲突的唯一裁决顺序：`interfaces.py`（契约） > 本文 > 各模块文档。

---

## 3. 一次启动发生了什么

```
python main.py
  │
  ├─ 1. parse_args()            自有参数 --mock/--log-level/--data-dir/--smoke-exit
  │                             （其余参数透传给 Qt，如 -style fusion）
  ├─ 2. prepare_runtime()       ensure_dirs → setup_logging → install_excepthook
  │                             数据目录：%APPDATA%/NexusAI（可被 NEXUS_AI_HOME 覆盖）
  ├─ 3. create_application()    QApplication + 应用元信息 + QSS
  ├─ 4. build_services()        逐槽位探测真实实现 → 协议校验 → Mock 兜底（见 §4）
  ├─ 5. create_main_window()    把 Services 注入 MainWindow（UI 已有 Mock 兜底逻辑）
  ├─ 6. window.show()
  └─ 7. _run_event_loop()       qasync.QEventLoop(app) → app.exec()
        │
        └─ 退出：shutdown_services()（shutdown/close/stop）→ shutdown_logging()
```

关键点：

- **第 4 步永不抛异常**。业务模块写错、依赖没装、构造函数崩溃，一律降级为 Mock 并记日志，
  用户看到的是"功能不可用"而不是"软件闪退"。
- **第 7 步用 qasync**：Qt 事件循环即 asyncio 循环，UI 里可以直接 `await`；
  未安装 qasync 时自动退回 `app.exec()`（异步服务不可用，但界面能开）。
- 信号在 `SIGINT/SIGTERM` 上被转成 `app.quit()`，Ctrl+C 能正常退出。

### 数据目录

```
%APPDATA%/NexusAI/
├── nexus.db        # Agent 02 的 SQLite 库
├── settings.json   # Agent 07 的键值设置（若不用 SQLite 表）
├── logs/nexus.log  # 滚动日志 5MB × 5
└── cache/          # 模型清单等临时缓存
```

统一通过 `nexus_ai.core.config.get_app_paths()` 取路径，**不要自己拼 `%APPDATA%`**——
否则测试无法隔离（`NEXUS_AI_HOME` 是唯一重定向手段）。

---

## 4. Services 装配规则（bootstrap.py）

`interfaces.Services` 有五个槽位：`characters` / `chat` / `providers` / `settings` / `voice`。
每个槽位按下列顺序探测，**第一个成功且满足协议的胜出**：

| 顺序 | 探测目标 | 说明 |
| --- | --- | --- |
| 1 | `nexus_ai.runtime.registry.build_services()` | Agent 08 的完整装配；返回 `Services` 时优先采用，其非空槽位不再覆盖 |
| 2 | 各服务工厂函数 | 见下表 |
| 3 | 各服务实现类 | `XxxServiceImpl()` 无参构造 |
| 4 | `nexus_ai.ui.viewmodels.mocks` 对应 Mock | 兜底，保证启动成功 |

| 槽位 | 工厂函数（推荐） | 实现类（备选） |
| --- | --- | --- |
| `characters` | `nexus_ai.services.characters.create_character_service` | `...service.CharacterServiceImpl` |
| `chat` | `nexus_ai.services.chat.create_chat_service` | `...service.ChatServiceImpl` |
| `providers` | `nexus_ai.services.providers.create_provider_service` | `...service.ProviderServiceImpl` |
| `settings` | `nexus_ai.services.settings.create_settings_service` | `...service.SettingsServiceImpl` |
| `voice` | `nexus_ai.services.voice.create_voice_service` | `...service.VoiceServiceImpl` |

**接入新服务无需改 `bootstrap.py`**：在 `services/<name>/__init__.py` 暴露
`create_<name>_service()`（约定**支持无参调用**，内部自行决定用 SQLite 还是内存仓库）即可。

装配报告（`report` 字典）的取值含义：

| 取值 | 含义 | 处理建议 |
| --- | --- | --- |
| `real:<模块>.<符号>` | 真实实现接入成功 | — |
| `registry` | 由 `runtime.registry` 提供 | — |
| `mock（not-implemented）` | 模块还没写 | 正常，等对应 Agent 交付 |
| `mock（missing-dependency:httpx）` | 代码写了但**库没装** | 装依赖：`pip install -e ".[http]"` |
| `mock（construct-error:...）` | 构造抛异常 | 通常是数据库/配置未就绪，看日志 traceback |
| `mock（protocol-mismatch）` | 方法签名不满足 `interfaces` 协议 | 实现方按契约补齐方法 |
| `mock（force-mock）` | `--mock` 启动 | 预期行为 |

启动日志会把五个槽位的来源都打出来，联调时先看这一行：

```
服务装配结果：characters=real:..., chat=mock（not-implemented）, ...
```

---

## 5. 一次对话的线程与数据流

```
[GUI 线程] 用户输入
   └─ ChatPage → ChatViewModel.send()
        └─ services.chat.send_message(..., on_chunk=, on_finished=, on_error=)
             │  立即返回 generation_id（绝不阻塞 GUI）
             ▼
[业务线程] ChatServiceImpl：拼 prompt → 调 Provider 流式接口 → 解析 SSE
             │  每收到一个 delta 调 on_chunk(text)
             │  结束/取消 → 落库 → on_finished(ChatMessage)
             ▼
[任意线程] 回调
   └─ ViewModel 用 Qt 信号 marshal 回 GUI 线程 → 渲染气泡
```

线程契约（来自 `interfaces.py`，业务侧必须遵守）：

1. **所有 `on_xxx` 回调可能来自任意线程**。业务侧不需要、也不应该碰 Qt；
   UI 侧负责 marshal。业务侧**不要**直接操作 widget。
2. **业务方法必须立即返回**，耗时操作放自己的线程/事件循环里；
   UI 不阻塞等待结果。
3. 取消语义收敛为"一次 `on_finished`"：取消后仍要回调，让 UI 把 `streaming` 置回 `False`。
4. 跨线程共享的数据类（`core.models`）视为**只读**；需要修改时由持有方串行化。

---

## 6. 共享数据类与契约同构

`interfaces.py`（UI 侧，Agent 09）与 `core/models.py`（业务侧，Agent 01）中的
`Character` / `ChatMessage` / `ProviderConfig` / `ConnectionTestResult` / `ProviderStatus`
是**同构副本**：字段名、顺序、类型、默认值完全一致。

- 业务层统一 `from nexus_ai.core.models import Character`，**不 import ui 包**；
- UI 侧继续用自己的那份，两侧靠"结构一致"天然互换（所有消费方都按属性访问，
  不做跨模块 `isinstance`）；
- `tests/core/test_models.py::test_dataclass_field_parity` 逐字段对比，
  **任何一方改字段而另一方未同步，测试立刻红**。

改字段的正确流程：Agent 09 改 `interfaces.py` → 通知 Agent 01 同步 `core/models.py`
（或反之）→ 两侧同时提交。

---

## 7. 版本、依赖与测试

### 版本单源

`src/nexus_ai/__init__.py::__version__` 是唯一版本号来源，`pyproject.toml` 的 `version`
必须与之相同（`tests/core/test_packaging.py` 校验）。打包脚本（Agent 10）从包内读取版本。

### 依赖分层

| 分类 | 内容 | 安装 |
| --- | --- | --- |
| 运行时 | `PySide6`、`qasync` | `pip install -e .` |
| dev | `pytest`、`pytest-qt` | `pip install -e ".[dev]"` |
| http | `httpx`（Agent 04/05） | `pip install -e ".[http]"` |
| voice | `sounddevice`、`faster-whisper`（Agent 06） | `pip install -e ".[voice]"` |
| packaging | `pyinstaller`、`pillow`（Agent 10） | `pip install -e ".[packaging]"` |

`pyproject.toml` 与 `requirements.txt` 双写，`tests/core/test_packaging.py` 校验一致性。

### 测试组织

| 目录 | 负责 | 命令 |
| --- | --- | --- |
| `tests/core` | Agent 01 | `pytest tests/core` |
| `tests/ui` | Agent 09 | `pytest tests/ui` |
| `tests/db` | Agent 02 | `pytest tests/db` |
| `tests/services/**`、`tests/voice` | Agent 03~07 | `pytest tests/services` |
| `tests/integration` | Agent 08 | `pytest tests/integration` |
| `tests/perf`、`tests/audit` | Agent 10 | `pytest tests/perf tests/audit` |

`pyproject.toml` 里已配置 `pythonpath = ["src"]`，**未安装也能直接跑测试**；
已注册的 marker（`gui` / `slow` / `integration` / `perf` / `audit` /
`requires_network` / `requires_model` / `requires_microphone`）请直接用，不要自造。

---

## 8. 协作约定速查

1. **只改自己那格**；缺字段/缺方法 → 提需求给对应 Agent。
2. **业务层不 import UI 实现**，只允许 `interface` 里的 Protocol 与数据类。
3. **不要自己 `logging.basicConfig`**，用 `nexus_ai.core.logging.get_logger(__name__)`；
   否则日志重复、文件句柄互相锁。
4. **不要自己拼数据目录**，用 `nexus_ai.core.config.get_app_paths()`。
5. **不要阻塞 GUI 线程**：单次调用 > 50ms 就要挪到线程/事件循环里；
   回调可从任意线程发起。
6. **qasync**：需要 `await` 时用 `ui.async_runner.schedule_coro` 已有的兼容路径，
   不要自建事件循环。
7. 新增第三方依赖 → 找 Agent 01 加进 `pyproject.toml` 的合适 extra，
   并同步 `requirements.txt`。
8. 交付前至少自测：`pytest tests/<你的目录>`，且 `pytest tests/ui tests/core` 不因你而红。

---

## 9. 已知缺口（截至 v0.1.0 骨架）

| 事项 | 影响 | 归属 |
| --- | --- | --- |
| `pip install -e .` 依赖 setuptools 构建后端 | 本机 Python 3.14 环境未预装 setuptools，需先 `pip install setuptools wheel`（或联网安装） | 环境 / Agent 01 |
| `services/providers` 需要 `httpx` | 未装时该槽位退回 Mock（启动日志会标注 `missing-dependency:httpx`） | Agent 05 / 环境 |
| `services/voice` 需要 `sounddevice` + ASR 模型 | 未装时退回 Mock | Agent 06 |
| `core.models` 与 `interfaces.py` 需人工保持同构 | 有测试守护，但仍需两侧协同提交 | 01 / 09 |
| 设置服务暂未复用 `core.config` 的数据目录 | `NEXUS_AI_HOME` 对其不生效，测试隔离不彻底 | Agent 07 |
