# Agent 07：设置服务与应用配置（SettingsService 实现）

## 公共背景（必读）
- 项目：Nexus AI —— Windows 桌面 AI 角色交互软件
- 技术栈：Python 3.12+，pytest
- 工作区：`C:\Users\Administrator\WorkBuddy\spaces\2026_11_20_21-59-01`
- **接口契约（唯一事实源）**：`src/nexus_ai/ui/viewmodels/interfaces.py`
  —— 你要实现其中的 `SettingsService` 协议：
  `get(key, default=None)` / `set(key, value)`
- 已消费的键（UI 设置页会读写，语义以
  `src/nexus_ai/ui/pages/settings_page.py` 为准）：
  - `ui.theme`（"dark"）
  - `chat.temperature`（0.0~2.0 float）、`chat.max_tokens`（int）、`chat.streaming`（bool）
  - `voice.enabled`（bool）、`voice.auto_tts`（bool）
- 参考语义：`src/nexus_ai/ui/viewmodels/mocks.py` 的 `MockSettingsService`。
- 铁律：不得修改 `src/nexus_ai/ui/**`；不得修改其他 Agent 目录。

## 你的职责
1. `src/nexus_ai/services/settings/schema.py`：设置项 Schema
   - 每个键：类型、默认值、取值范围/枚举、中文描述、是否需要重启生效
   - `validate(key, value)` 校验；未知键允许写入但打日志
2. `src/nexus_ai/services/settings/service.py`：`SettingsServiceImpl`
   - 存储：JSON 文件（`%APPDATA%/NexusAI/settings.json`），
     若 Agent 02 的 `settings_kv` 表可用则优先走仓库（工厂探测，二选一）
   - 写入原子化（临时文件 + os.replace），带文件锁
   - `changed_callbacks`：可选的订阅机制（超出协议的部分做成可选方法，
     不破坏 runtime_checkable）
   - get 时做 schema 修正（类型不对自动回默认值并打日志）
3. `src/nexus_ai/services/settings/__init__.py`：
   `create_settings_service() -> SettingsService`
4. `tests/services/settings/**`：
   - 默认值齐全（UI 消费的 6 个键必须都有默认）
   - set → 重启进程（重新实例化）后 get 值保持
   - 并发 set 不损坏文件；损坏的 JSON 文件能自动恢复为默认
   - schema 校验：temperature 传 5.0 被拒绝或钳制（说明你的选择）

## 文件所有权（只能改这些）
- `src/nexus_ai/services/settings/**`、`tests/services/settings/**`

## 并行协作约定
- Agent 06/05/04 会读 `voice.*` / `providers.*` / `chat.*` 键；
  把你的 schema 表写到 `docs/settings_schema.md`（公共文档可写），
  供其他 Agent 对齐键名。
- 数据目录路径若 Agent 01 的 `core/config.py` 已就绪则复用；
  未就绪时自带 `_appdata_dir()` 兜底。

## 验收标准
1. `pytest tests/services/settings` 全通过
2. `isinstance(obj, SettingsService)` 通过
3. settings.json 读写延迟 < 5ms（内存缓存 + 异步落盘）

## 交付
上述文件 + `docs/settings_schema.md` + 验收输出说明。
