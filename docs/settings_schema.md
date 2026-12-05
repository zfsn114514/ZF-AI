# Nexus AI 设置项 Schema（公共对齐文档）

> 维护者：Agent 07（设置服务）。本文档是设置键名的**公共事实源**，
> Agent 04（聊天）/ 05（Provider）/ 06（语音）/ 08（集成）请按本表读写键名。
> 代码层面同一张表由 `src/nexus_ai/services/settings/schema.py` 的 `SCHEMA` 导出，
> 分组元信息由 `services.settings.SETTING_GROUPS` 导出（Agent 09 据此自动生成设置页分组）。

## 访问方式

```python
from nexus_ai.services.settings import create_settings_service

settings = create_settings_service()
settings.get("chat.temperature")          # 未设置时自动回 Schema 默认值
settings.set("chat.temperature", 0.9)     # 越界自动钳制，不抛异常
```

- 实现满足 `nexus_ai.ui.viewmodels.interfaces.SettingsService` 协议
  （`isinstance` 检查通过），工厂函数签名兼容 Agent 08 的运行时注册表
  （`create_settings_service()` 无参调用）。
- **存储路径统一由 `core.config.get_app_paths()` 决定**（V0.2 修复）：
  默认 `%APPDATA%/NexusAI/settings.json`，`NEXUS_AI_HOME` 可整体重定向，
  与数据库、日志目录保持一致。
  - 老环境变量 `NEXUS_AI_DATA_DIR` 仍兼容（仅在未设置 `NEXUS_AI_HOME` 时生效）。
  - JSON 后端：原子写（临时文件 + `os.replace`）+ 跨进程文件锁。
  - Agent 02 的 `settings_kv` 仓库后端为可选项：
    `create_settings_service(prefer_repository=True)` 或
    环境变量 `NEXUS_AI_SETTINGS_BACKEND=sqlite`。默认仍用 JSON，
    以免老用户已有的 `settings.json` 配置"消失"。
- 写入为内存缓存 + 异步防抖落盘（200ms 合并窗口），
  get/set 平均延迟 <5ms；进程退出自动兜底落盘。
- 可选订阅（超出协议部分，不影响 `isinstance`）：

```python
def on_change(key, old_value, new_value): ...
settings.add_changed_callback(on_change)
settings.remove_changed_callback(on_change)
```

回调在 `set` 调用线程**同步执行**；单个回调抛异常不影响其他回调。

## 校验规则（V0.2：不再向 UI 抛异常）

| 情况 | 行为 |
| --- | --- |
| 数值越界（如 `chat.temperature=5.0`） | **钳制**到 `[min, max]`，附提示日志 |
| bool 传 `0/1/"true"/"false"/"yes"/"no"/"on"/"off"` | 归一化为 `True/False` |
| 字符串格式非法（如 `proactive.quiet_hours`） | 回默认值，附提示日志 |
| 类型完全不匹配（如 float 键写 str） | 回默认值，附提示日志 |
| 枚举外取值（如 `ui.theme="blue"`） | 回默认值，附提示日志 |
| 未知键写入 | 允许，打 WARNING 日志 |
| `set(key, None)` | 恢复该键默认值 |
| 存储值类型损坏（外部改坏 JSON） | `get` 时自动回默认值并打 WARNING |

## Schema 表

### 界面

| 键 | 类型 | 默认值 | 取值 | 需重启 | 说明 |
| --- | --- | --- | --- | --- | --- |
| `ui.theme` | str | `"dark"` | `dark` / `light` | 否 | 界面主题 |
| `ui.language` | str | `"zh-CN"` | `zh-CN` / `en-US` | **是** | 界面语言 |

### 对话（Agent 04 消费）

| 键 | 类型 | 默认值 | 取值 | 需重启 | 说明 |
| --- | --- | --- | --- | --- | --- |
| `chat.temperature` | float | `0.7` | 0.0 ~ 2.0（钳制） | 否 | 采样温度 |
| `chat.max_tokens` | int | `2048` | 1 ~ 131072 | 否 | 单次回复最大 token 数 |
| `chat.streaming` | bool | `true` | — | 否 | 是否流式输出 |
| `chat.history_turns` | int | `12` | 0 ~ 50 | 否 | 上下文保留最近几轮 |
| `chat.anti_repeat` | bool | `true` | — | 否 | 检测复读式输出并自动截断 |
| `chat.thinking_timeout` | int | `60` | 0 ~ 600（0 不限） | 否 | 思考阶段时长上限，超时改为直接作答 |
| `chat.reply_timeout` | int | `300` | 0 ~ 1800（0 不限） | 否 | 单次生成总时长上限 |

### 语音（Agent 06 消费）

| 键 | 类型 | 默认值 | 取值 | 需重启 | 说明 |
| --- | --- | --- | --- | --- | --- |
| `voice.mode` | str | `"s2s"` | `s2s` / `turn` | 否 | `s2s` 连续语音对话（可插话）；`turn` 一句一答，回复后再听 |
| `voice.asr_backend` | str | `"paraformer"` | `paraformer` / `vosk` / `whisper` | 否 | 识别后端；默认 Streaming Paraformer Bilingual 中英双语流式 |
| `voice.enabled` | bool | `true` | — | 否 | 是否启用语音功能 |
| `voice.auto_tts` | bool | `false` | — | 否 | 回复后自动朗读 |
| `voice.asr_language` | str | `"auto"` | 自由文本 | 否 | 识别语言（auto 跟随系统） |
| `voice.tts_rate` | float | `1.0` | 0.5 ~ 2.0（钳制） | 否 | 合成语速倍率 |

### 模型服务（Agent 05 消费）

| 键 | 类型 | 默认值 | 取值 | 需重启 | 说明 |
| --- | --- | --- | --- | --- | --- |
| `providers.default_provider_id` | str | `""` | 自由文本 | 否 | 默认 Provider（空为自动选择） |

### 记忆（Agent 06/记忆模块消费）

| 键 | 类型 | 默认值 | 取值 | 需重启 | 说明 |
| --- | --- | --- | --- | --- | --- |
| `memory.auto_extract` | bool | `true` | — | 否 | 对话后自动提炼记忆 |
| `memory.extract_limit` | int | `5` | 1 ~ 20 | 否 | 每次最多提炼几条 |
| `memory.inject_max_items` | int | `8` | 0 ~ 30 | 否 | 每轮对话最多注入几条记忆 |
| `memory.inject_budget_tokens` | int | `1200` | 200 ~ 8000 | 否 | 记忆占用的上下文预算（token） |
| `memory.min_importance` | float | `0.3` | 0.0 ~ 1.0 | 否 | 低于该重要性的记忆不注入 |

### 关系

| 键 | 类型 | 默认值 | 取值 | 需重启 | 说明 |
| --- | --- | --- | --- | --- | --- |
| `relationship.enabled` | bool | `true` | — | 否 | 启用关系演化 |
| `relationship.sensitivity` | float | `1.0` | 0.1 ~ 5.0 | 否 | 关系变化速度倍率 |

### 虚拟生活

| 键 | 类型 | 默认值 | 取值 | 需重启 | 说明 |
| --- | --- | --- | --- | --- | --- |
| `simulation.enabled` | bool | `true` | — | 否 | 关闭软件后虚拟时间继续推进 |
| `simulation.speed` | float | `1.0` | 0.1 ~ 24.0 | 否 | 虚拟时间流速（1.0 = 与真实时间同速） |
| `journal.auto_generate` | bool | `true` | — | 否 | 自动生成角色日记 |

### 主动消息（已实现：`services/proactive/`）

| 键 | 类型 | 默认值 | 取值 | 需重启 | 说明 |
| --- | --- | --- | --- | --- | --- |
| `proactive.enabled` | bool | `false` | — | 否 | 允许角色主动发起消息（开关即时启停巡检线程） |
| `proactive.max_per_day` | int | `3` | 0 ~ 20 | 否 | 每个角色每天最多主动发送几条 |
| `proactive.quiet_hours` | str | `"23:00-08:00"` | `HH:MM-HH:MM` | 否 | 免打扰时段（支持跨零点，格式非法回默认值） |
| `proactive.idle_minutes` | int | `45` | 5 ~ 1440 | 否 | 用户沉默多久后角色主动开口 |
| `proactive.followup_minutes` | int | `12` | 3 ~ 240 | 否 | 发了没回时，隔多久再追问 |
| `proactive.max_nudges` | int | `2` | 0 ~ 5 | 否 | 未回复时最多连续追问几条（0 = 只发不追问） |

### 对话表现

| 键 | 类型 | 默认值 | 取值 | 需重启 | 说明 |
| --- | --- | --- | --- | --- | --- |
| `chat.segment_reply` | bool | `true` | — | 否 | 长回复拆成多条短气泡依次出现 |

## 分组元信息（Agent 09）

```python
from nexus_ai.services.settings import SETTING_GROUPS

for group_id, label, keys in SETTING_GROUPS:
    ...  # 逐组渲染；keys 为该组包含的设置键
```

当前分组：`ui`（界面）、`chat`（对话）、`voice`（语音）、`providers`（模型服务）、
`memory`（记忆）、`relationship`（关系）、`simulation`（虚拟生活）、
`proactive`（主动消息）。**新增配置项只需登记到 `SCHEMA` 并加入对应分组，
UI 代码无需改动。**

> `providers` 分组在新界面是**自定义面板**（Provider 列表 + 新建/编辑/删除 +
> 扫描模型 / 测试连接），不再只是自动表单；它调用 `/api/v2/providers` 系列接口。

## 扩展约定

- 新增键：在 `schema.py` 的 `SCHEMA` 登记（类型、默认值、`label`、中文说明、
  可选 `choices`/`minimum`/`maximum`/`pattern`），并加入 `SETTING_GROUPS` 的
  相应分组，同时更新本表。
- 未登记的键也能读写（带 WARNING），因此可以先用后补，不会互相阻塞。
- 测试环境用环境变量 `NEXUS_AI_HOME` 指向临时目录隔离存储；
  服务实现读取的是 `core.config` 的路径，与数据库/日志完全一致。
