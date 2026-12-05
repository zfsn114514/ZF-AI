# Agent 09（你，UI 工程师）：UI 深化与真实服务适配

## 公共背景（必读）
- 项目：Nexus AI —— Windows 桌面 AI 角色交互软件
- 技术栈：Python 3.12+，PySide6 6.12，Qt Widgets，qasync，pytest-qt
- 工作区：`C:\Users\Administrator\WorkBuddy\spaces\2026_11_20_21-59-01`
- **已完成**：UI V0.1 全量（`src/nexus_ai/ui/**`，27 项测试全通过，
  截图见 `screenshots/`），接口契约在 `viewmodels/interfaces.py`
- V0.1 有意的边界（本次要处理的部分见下）
- 其他 Agent 正在并行实现：core/models.py（Agent 01）、SQLite 仓库（Agent 02）、
  CharacterService（03）/ ChatService（04）/ ProviderService（05）/
  VoiceService（06）/ SettingsService（07）、registry 装配（08）

## 你的文件所有权（只能改这些）
- `src/nexus_ai/ui/**`、`tests/ui/**`
- **禁止**修改业务层任何代码；发现契约不满足时向主控提需求或写适配层

## 本期职责（按优先级）
1. **数据类切换到共享源**
   - Agent 01 的 `src/nexus_ai/core/models.py` 就绪后，把
     `viewmodels/interfaces.py` 里的数据类改为 `from nexus_ai.core.models import ...`
     （接口协议与 Services 留在 interfaces.py），保证全项目单一数据源；
     core 未就绪时保持现状（try/except 兼容导入）
2. **补齐错误重试路径**（V0.1 遗留）
   - `chat_page.py` 的 `_retry_last` 当前是空壳（重试按钮被隐藏）：
     实现完整重试——记录失败的用户输入，重试时重发并清理旧的失败占位气泡
   - 错误横幅区分：网络错误（可重试）/配置错误（引导打开 Provider 配置）
3. **清空对话与业务侧联动**
   - 通过 ChatService 协议新增约定（向主控提需求：协议加
     `clear_history(character_id)`），UI 侧先按"有则调用、无则仅清界面"
     的探测方式实现（`hasattr` 探测，不破坏 Mock）
4. **Provider 状态呈现增强**
   - error 态时顶栏药丸可点击 → 直接打开 ProviderConfigDialog
   - connecting 态旋转动画（QTimer 驱动的字符动画即可，别引大依赖）
5. **真实服务联调适配**
   - 用 Agent 03/05/07 的真实服务替换 Mock 跑通主流程
     （改 `tests/ui/conftest.py` 的夹具，支持"真实服务可用时自动切换"）
   - 联调中发现契约缺口（如 ChatService 缺 clear_history）记入
     `src/nexus_ai/ui/README.md` 的"接口需求"小节并同步主控
6. **UI 测试补充**：重试路径、清空联动、药丸点击、mock/real 双夹具回归

## 验收标准
1. 原有 27 项测试 + 新增测试全部通过
2. `pytest tests/ui` 在 Mock 与真实服务两种夹具下都绿（真实服务未完成时自动跳过）
3. 失败→重试→成功路径人工走通；窗口关闭无残留线程告警

## 交付
上述改动 + 新截图（重试路径、error 态药丸）+ 更新的 README 接口需求清单。
