# Agent 07（你，设置服务）：V0.2 设置项扩展

## 公共背景

- 工作区：`C:\Users\Administrator\WorkBuddy\spaces\2026_11_20_21-59-01`
- **V0.1 已完成**：`services/settings/`（`SCHEMA` + `validate` + `SettingsServiceImpl`，
  内存缓存 + 防抖落盘 + 跨进程文件锁），`ui/pages/settings_page.py` 消费 6 个键
- **已知问题**：`services/settings/service.py` 的 `default_settings_path()` **自己拼了
  `%APPDATA%`**，没有复用 `core.config.get_app_paths()`，导致环境变量
  `NEXUS_AI_HOME` 对它无效、测试隔离不彻底。**本期必须修**。

## 你的文件所有权

- `src/nexus_ai/services/settings/**`
- `tests/settings/**`

**禁止**：改 `ui/pages/settings_page.py`（那是 Agent 09 的，你只负责提供配置项与接口）

## 本期职责

### 1. 修路径接线（P1）

`default_settings_path()` 改为：

```python
def default_settings_path() -> Path:
    """设置文件路径：与数据库、日志统一由 core.config 决定。

    不再自行拼接 %APPDATA%——否则 NEXUS_AI_HOME / --data-dir 只对部分模块生效，
    测试之间会互相污染。
    """
    from nexus_ai.core.config import get_app_paths
    return get_app_paths().data_dir / "settings.json"
```

保留 `NEXUS_AI_DATA_DIR` 环境变量的兼容读取（老用户可能设过）。

### 2. 新增设置项（分组 + 默认值 + 校验 + 范围）

在 `schema.py` 的 `SCHEMA` 追加以下键。**每一项都要有 `label`、`default`、
`type`、可选 `choices`/`min`/`max`，并写中文说明**（UI 会直接展示）：

```python
# ---- 记忆 ----
"memory.auto_extract":      bool,  default=True,
    # 对话后自动提炼记忆
"memory.extract_limit":     int,   default=5,    min=1, max=20,
    # 每次最多提炼几条
"memory.inject_max_items":  int,   default=8,    min=0, max=30,
    # 每轮对话最多注入几条记忆
"memory.inject_budget_tokens": int, default=1200, min=200, max=8000,
    # 记忆占用的上下文预算
"memory.min_importance":    float, default=0.3,  min=0.0, max=1.0,
    # 低于该重要性的记忆不注入

# ---- 关系 ----
"relationship.enabled":     bool,  default=True,
    # 启用关系演化
"relationship.sensitivity": float, default=1.0, min=0.1, max=5.0,
    # 关系变化速度倍率

# ---- 虚拟生活 ----
"simulation.enabled":       bool,  default=True,
    # 关闭软件后虚拟时间继续推进
"simulation.speed":         float, default=1.0, min=0.1, max=24.0,
    # 虚拟时间流速（1.0 = 与真实时间同速）
"journal.auto_generate":    bool,  default=True,
    # 自动生成角色日记

# ---- 主动消息（本期只做配置，实现由后续版本负责）----
"proactive.enabled":        bool,  default=False,
"proactive.max_per_day":    int,   default=3, min=0, max=20,
"proactive.quiet_hours":    str,   default="23:00-08:00",
    # 免打扰时段，格式 HH:MM-HH:MM

# ---- 对话 ----
"chat.history_turns":       int,   default=12, min=0, max=50,
    # 上下文保留最近几轮
```

### 3. 校验逻辑补强

`validate()` 需支持：
- `int` / `float` 越界 → **钳制**并返回提示（不是抛错）
- `bool` 传 `0/1/"true"/"false"` → 规范化为 `True/False`
- `str` 的 `quiet_hours` 用正则 `^\d{2}:\d{2}-\d{2}:\d{2}$` 校验，格式非法回默认值
- 未知键 → 记 warning 但允许写入（老版本兼容）

### 4. 变更订阅的线程安全

已有 `add_changed_callback`。要求：
- 回调**在 set 调用线程同步执行**（文档已如此声明，保持不变）
- 单个回调抛异常不影响其他回调
- 补充测试：注册 3 个回调，第 2 个抛异常，第 1、3 个仍被调用

### 5. 导出给 UI 的分组元信息

`__init__.py` 增加：

```python
SETTING_GROUPS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("memory", "记忆", ("memory.auto_extract", ...)),
    ("relationship", "关系", (...)),
    ("simulation", "虚拟生活", (...)),
    ("proactive", "主动消息", (...)),
    ("chat", "对话", (...)),
)
```

Agent 09 会遍历它自动生成设置页分组，**新增配置项不需要改 UI 代码**。

## 验收标准

```bash
pytest tests/settings -q

# 路径隔离验证（关键）
python -c "
import os
os.environ['NEXUS_AI_HOME'] = r'C:\temp\nexus_test'
from nexus_ai.services.settings import create_settings_service
s = create_settings_service()
s.set('memory.inject_max_items', 99)   # 越界
print('clamped ->', s.get('memory.inject_max_items'))   # 应为 30
print('path ->', s._backend.path)
assert 'nexus_test' in str(s._backend.path)
"

# 新键全部可读
python -c "
from nexus_ai.services.settings import SCHEMA, UI_CONSUMED_KEYS
print(len(SCHEMA), 'keys'); print(sorted(SCHEMA)[:5])
"
```

## 禁止事项

- ❌ 不要删除或重命名 V0.1 已有的 6 个键（UI 与测试在依赖）
- ❌ 不要在 `default_settings_path()` 里再拼 `%APPDATA%`
- ❌ 不要让校验失败抛异常给 UI（钳制 + 回默认值）
- ❌ 不要改 `ui/pages/settings_page.py`（改 UI 找 Agent 09）
- ❌ 不要在这个服务里塞业务逻辑（比如"到了免打扰时段就不发消息"属业务层）
