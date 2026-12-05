# Agent 01：项目骨架、启动入口与核心类型

## 公共背景（必读）
- 项目：Nexus AI —— Windows 桌面 AI 角色交互软件（聊天 + 角色扮演，界面已完成）
- 技术栈：Python 3.12+，PySide6 6.12，Qt Widgets，qasync，SQLite（业务侧）
- 工作区：`C:\Users\Administrator\WorkBuddy\spaces\2026_11_20_21-59-01`
- 已完成：UI 层 `src/nexus_ai/ui/**`（27 项 pytest-qt 测试全通过），Mock 预览可运行
- **接口契约（唯一事实源）**：`src/nexus_ai/ui/viewmodels/interfaces.py`
  定义了 CharacterService / ChatService / ProviderService / SettingsService /
  VoiceService 协议与数据类 Character / ChatMessage / ProviderConfig /
  ConnectionTestResult / ProviderStatus 及 Services 注入结构。
  所有 `on_xxx` 回调可能来自任意线程；UI 侧用 Qt 信号 marshal 回 GUI 线程。
- 铁律：不得修改 `src/nexus_ai/ui/**`（归 Agent 09）；业务层禁止反向依赖 UI 层；
  测试统一用 pytest。
- Python 环境：`C:\Users\Administrator\AppData\Local\Programs\Python\Python314\python.exe`
  已装 PySide6 6.12.0 / qasync / pytest-qt。

## 你的职责
项目当前只有 UI，没有任何工程化骨架。你负责让项目"能被正确安装、启动、装配"：

1. `pyproject.toml`（项目元数据、src 布局、依赖声明、pytest 配置）
2. `requirements.txt`（与 pyproject 一致）
3. `src/nexus_ai/__init__.py`（版本号 `__version__ = "0.1.0"`）
4. `src/nexus_ai/core/models.py` —— **共享数据类**：把
   `interfaces.py` 中的 Character / ChatMessage / ProviderConfig /
   ConnectionTestResult / ProviderStatus 照抄过来（字段完全一致），
   作为后续所有业务服务的唯一导入源
5. `src/nexus_ai/core/logging.py`（统一日志：控制台 + 滚动文件 `%APPDATA%/NexusAI/logs/`）
6. `src/nexus_ai/core/config.py`（应用数据目录解析：`%APPDATA%/NexusAI/`，含 db 路径）
7. `main.py` + `bootstrap.py` —— 应用启动入口：
   - bootstrap 负责创建 Services(...)：逐个尝试导入各业务服务模块，
     **未实现的槽位自动用 `nexus_ai.ui.viewmodels.mocks` 兜底**（参考
     `src/nexus_ai/ui/viewmodels/mocks.py` 的用法，见 `src/nexus_ai/ui/app.py` 的
     `build_mock_services`），保证任何时刻双击启动都不崩
   - main.py：创建 QApplication、应用 QSS、调 `create_main_window(services=...)`、exec
8. `docs/architecture.md`（模块划分图 + 各 Agent 文件所有权表）

## 文件所有权（只能改这些）
- 根目录：`pyproject.toml`、`requirements.txt`、`main.py`、`bootstrap.py`、`README.md`
- `src/nexus_ai/__init__.py`、`src/nexus_ai/core/**`
- `docs/**`（除 `docs/agent_prompts/**`）
- `tests/core/**`
- **禁止**创建或修改其他目录（业务服务归 Agent 02~07，运行时归 Agent 08，
  UI 归 Agent 09，打包归 Agent 10）

## 验收标准
1. `python -m pip install -e .` 成功
2. `python main.py` 能启动窗口（此时业务槽位为 Mock）
3. `pytest tests/core` 通过，且**原有 `pytest tests/ui` 27 项仍全部通过**
4. `bootstrap.build_services()` 返回 `Services` 对象，且对缺失模块有日志提示

## 交付
上述文件 + 运行验证说明（贴关键命令输出）。
