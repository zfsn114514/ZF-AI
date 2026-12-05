# Agent 03：角色服务（CharacterService 实现）

## 公共背景（必读）
- 项目：Nexus AI —— Windows 桌面 AI 角色交互软件
- 技术栈：Python 3.12+，pytest
- 工作区：`C:\Users\Administrator\WorkBuddy\spaces\2026_11_20_21-59-01`
- **接口契约（唯一事实源）**：`src/nexus_ai/ui/viewmodels/interfaces.py`
  —— 你要实现其中的 `CharacterService` 协议：
  `list_characters / get_character / save_character / delete_character`
  （数据类 Character：id/name/persona/greeting/tags/avatar_color/model_id/...）
- 已有参考实现：`src/nexus_ai/ui/viewmodels/mocks.py` 的 `MockCharacterService`
  （内存版，含 4 个预置角色），**语义以其为基准**：save 无 id 时生成 id 并
  返回完整对象；delete 幂等。
- 铁律：不得修改 `src/nexus_ai/ui/**`；不得修改其他 Agent 目录；
  方法不得阻塞超过 50ms（UI 在线程池里调用你，慢查询放你自己的线程）。

## 你的职责
1. `src/nexus_ai/services/characters/service.py`：`CharacterServiceImpl`
   - 实现 interfaces.CharacterService 全部四个方法（语义与 Mock 一致）
   - 数据读写走 **Repository 协议**（Agent 02 会提供 SQLite 实现）；
     你自带 `InMemoryCharacterRepository` 兜底，保证独立可用
   - save 时做输入校验（名称非空、长度上限），失败抛 `ValueError`
   - 每个方法带 `logging` 计时日志（>50ms 打 warning）
2. `src/nexus_ai/services/characters/__init__.py`：
   `create_character_service(repository=None) -> CharacterService` 工厂，
   repository 为 None 时自动尝试 `from nexus_ai.db import Database`，
   失败则用内存仓库
3. 预置角色：首次启动时若库为空，写入 Mock 里同款的 4 个演示角色
   （林小柔/阿尔法/老王/星尘，含 persona/greeting/tags）
4. `tests/services/characters/**`：协议符合性测试
   （建议用参数化夹具同时测内存仓库与 SQLite 仓库两套实现）

## 文件所有权（只能改这些）
- `src/nexus_ai/services/characters/**`、`tests/services/characters/**`

## 并行协作约定
- Agent 02 的 SQLite 仓库未就绪时，你的内存仓库保证你独立交付；
  就绪后仅改工厂函数一处接线。
- **不得**为了实现服务去修改 interfaces.py 或 core/models.py；缺字段
  就向主控/Agent 09 提需求。

## 验收标准
1. `pytest tests/services/characters` 全通过
2. 你的实现能通过"协议符合性测试"：用
   `isinstance(obj, CharacterService)`（runtime_checkable）校验
3. 1000 个角色的 list_characters < 100ms

## 交付
上述文件 + 验收输出说明。
