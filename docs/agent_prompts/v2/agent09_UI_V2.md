# Agent 09（你，UI 工程师）：四个新页面 + 记忆页对照

## 公共背景

- 工作区：`C:\Users\Administrator\WorkBuddy\spaces\2026_11_20_21-59-01`
- **V0.1 已完成**：`ui/**` 全部（对话页 581 行、设置页、对话框、组件、主题），
  `tests/ui/**` 27 项全绿，随后由你深化到 133 项全绿
- **V0.2 已由 Agent 01 完成一个完整样板**：记忆管理页。**这是你本次的唯一模板，请逐行读**：

```
src/nexus_ai/ui/viewmodels/memory_vm.py     ViewModel（187 行）
src/nexus_ai/ui/pages/memory_page.py        页面（约 470 行）
src/nexus_ai/ui/theme.py                    新增 "记忆管理页" 样式段
src/nexus_ai/ui/main_window.py              导航接入（PAGE_MEMORY=1）
src/nexus_ai/ui/viewmodels/mocks.py         MockMemoryService
tests/memory/test_memory.py                 ViewModel 测试
```

**样板做到的 6 件事，你的四个页面都必须做到**：
1. ViewModel 只管状态与业务调用，**不 import 任何 Qt 控件**
2. 所有异常在 ViewModel 里转成 `operation_failed` 信号，**页面回调里绝不抛异常**
3. 页面只设 `objectName`，样式全部写在 `theme.py`
4. 空状态有文案 + 引导（不是空白一片）
5. 耗时操作（>50ms）走 `QThreadPool`，结果用信号回传
6. 首次 `showEvent` 才加载数据（避免构造期查库拖慢启动）

## 你的文件所有权

- `src/nexus_ai/ui/**`
- `tests/ui/**`

**禁止**：改 `services/**`、`db/**`、`core/**`。需要新接口或数据类，写进
`docs/contract_requests.md`。

## 本期职责：四个新页面

### 页面 1：关系图谱（`pages/relationship_page.py`）

导航项 `🕸 关系`，插入位置：记忆之后、设置之前。

内容：
- 顶部：角色下拉（选"从谁看"）
- 主体：以该角色为中心的**关系卡片列表**（不做力导向图，Qt Widgets 里画图代价高、
  且信息密度低；用卡片 + 进度条更实用）
- 每张卡片：对方头像色块 + 名字 + 关系阶段标签 + 好感度进度条（-1~1，负值用红色）
  + 信任度进度条 + 最后互动时间
- 空状态："还没有互动记录。和 TA 聊几句，关系就会开始变化。"
- 关系阶段用颜色区分：stranger 灰 / acquaintance 蓝 / friend 绿 / close 紫 / intimate 粉

边界：`to_character_id == "__user__"` 时显示为「你」。

### 页面 2：角色日记（`pages/journal_page.py`）

导航项 `📔 日记`。

内容：
- 角色下拉 + 日期列表（左侧窄栏，按 entry_date 倒序）
- 右侧：选中日期的日记正文，像读一本书（大行距、衬线感、无输入框）
- 底部：`+ 补记一条` 按钮 → 弹输入框手动添加
- 心情用一行小字标注（愉快 / 平静 / 低落），配不同颜色
- 空状态："TA 还没有写下什么。多聊几天，这里会慢慢长出来。"

### 页面 3：生活时间线（`pages/timeline_page.py`）

导航项 `⏱ 时间线`。

内容：
- 顶部大号显示角色的**虚拟当前时间**（每秒刷新一次显示，但只走 UI 时间，
  不每次查库——查库由 `SimulationService.tick()` 每分钟一次驱动）
- 垂直线 + 事件节点列表（时间 + 事件摘要），最近的在上
- 右上角显示「流速 ×1.0」来自设置项 `simulation.speed`
- 空状态："这段生活还没有记录。"

### 页面 4：人格调试器（`pages/persona_debugger_page.py`）

导航项 `🧪 人格调试`。

这是**开发者视角的工具页**，价值在于"角色为什么这样说话"可解释：

- 左：`PersonaSpec` 各字段的编辑器（identity / background / speech_style /
  values / taboos / quirks）
- 右：**实时编译预览**——调用 `PersonaCompiler.compile()` 显示最终 System Prompt，
  带 token 估算与记忆条数
- 底部：`复制 Prompt` 按钮
- 记忆注入明细：列出本次会注入哪几条记忆、各自 importance、总共占多少 token
- 若 `PersonaCompiler` 不可用，退化显示 raw persona 字符串并提示

### 页面 5（改造）：角色编辑器扩展

`dialogs/character_editor.py` 增加：
- 模型绑定下拉（Provider + 模型，来自 `ModelRouter.list_bindings()` 与
  `ProviderService.list_providers()`）
- 「编辑结构化人格」入口 → 打开人格调试器页并定位到该角色

### 导航与页面栈最终形态

```python
PAGE_CHAT = 0
PAGE_MEMORY = 1
PAGE_RELATIONSHIP = 2
PAGE_JOURNAL = 3
PAGE_TIMELINE = 4
PAGE_PERSONA = 5
PAGE_SETTINGS = 6
```

`FUTURE_MODULES` 只剩「📈 性能监控」一项（或干脆删掉，看 Agent 10 是否实现）。

## 接口约定

你不等待后端。用 `mocks.py` 里的 Mock 开发，Mock 需要新增：

```python
class MockRelationshipService:  # 3 个关系样本
class MockJournalService:       # 5 天日记样本
class MockSimulationService:    # 虚拟时间 + 8 条事件
```

在 `Services` 里加槽位 —— **这一步 Agent 01 已经做完了**：
`relationship` / `journal` / `simulation` / `persona` 四个字段已在
`ui/viewmodels/interfaces.py` 的 `Services` 里预置（带默认值 None），
协议也已给出（`RelationshipService` / `JournalService` /
`SimulationService` / `PersonaCompilerProtocol`）。**你直接用即可，不要再改这个文件。**

你只需在 `mocks.py` 里补 Mock 实现，并让 `bootstrap.py` / `registry.py`
能装配这些槽位（这两处是 Agent 08 的文件，通过 `docs/contract_requests.md` 协调）。

**`Services` 加字段是向后兼容的**（有默认值 `None`），但 `bootstrap` 与 `registry`
必须同步加槽位，否则永远是 Mock。

## 验收标准

```bash
pytest tests/ui -q          # 原有 133 项不得回归
pytest tests/ui/test_new_pages.py -q

# 每个页面至少 3 个测试：
#   1. 空状态正确显示
#   2. 有数据时条目数量正确
#   3. 服务抛异常时显示错误横幅而不是崩溃
```

人工验收：`python main.py` 打开，**7 个导航项全部可点，无灰色占位**。

## 禁止事项

- ❌ 不要在页面里 import `nexus_ai.services.*` 或 `nexus_ai.db.*`（只能通过 `Services`）
- ❌ 不要在页面里直接执行 SQL 或 HTTP
- ❌ 不要写内联 `setStyleSheet(...)`（除动态颜色外，一律进 `theme.py`）
- ❌ 不要在 `__init__` 里查库（用 `showEvent` + `_loaded` 标志）
- ❌ 不要让 Qt 回调抛异常（一律转信号）
- ❌ 不要改 `PAGE_CHAT` / `PAGE_MEMORY` 的既有索引（有测试断言）
