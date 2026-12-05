# Agent 08：运行时装配与集成联调（ServiceRegistry）

## 公共背景（必读）
- 项目：Nexus AI —— Windows 桌面 AI 角色交互软件
- 技术栈：Python 3.12+，PySide6 6.12 + qasync（UI 主循环即 asyncio 循环）
- 工作区：`C:\Users\Administrator\WorkBuddy\spaces\2026_11_20_21-59-01`
- **接口契约（唯一事实源）**：`src/nexus_ai/ui/viewmodels/interfaces.py`
  中的 `Services` dataclass（characters/chat/providers/settings/voice 五个槽位）。
  主控把各服务实例填进去传给 `create_main_window(services=...)` 即完成接线。
- 参考用法：`src/nexus_ai/ui/app.py` 的 `build_mock_services()`、
  `src/nexus_ai/ui/viewmodels/mocks.py`。
- 铁律：不得修改 `src/nexus_ai/ui/**`；不得修改其他 Agent 的业务目录
  （`src/nexus_ai/services/**`、`src/nexus_ai/db/**`、`src/nexus_ai/core/**`）；
  main.py/bootstrap.py 归 Agent 01——你需要入口改动时向主控/Agent 01 提需求
  （或交付补丁建议写进你的报告，不直接改）。

## 你的职责
你是"粘合层"：让 10 个 Agent 的产出最终拼成能跑的产品。

1. `src/nexus_ai/runtime/registry.py`：`ServiceRegistry`
   - `build_services() -> Services`：按优先级逐个探测真实服务
     （`try: from nexus_ai.services.characters import create_character_service`
     → 失败用 Mock 兜底），每个槽位的最终来源打日志
   - 探测逻辑基于协议名与工厂函数约定（见各服务 Agent 的
     `__init__.py` 约定），**不 import 具体实现类的内部符号**
2. `src/nexus_ai/runtime/lifecycle.py`：生命周期
   - 启动顺序：config → db → settings → characters → providers → chat → voice
   - `shutdown()`：停止生成、停止探活、停止录音、关闭 db（注册 cleanup 钩子）
3. `src/nexus_ai/runtime/qasync_loop.py`：
   - 提供 `install_qasync(app) -> loop` 说明与封装：
     主控用 qasync.QEventLoop(app) 作为 asyncio 循环，
     服务层的协程如何被安全调度（对照 `src/nexus_ai/ui/async_runner.py`
     的 `schedule_coro` 已有的兼容逻辑）
4. `tests/integration/**`：端到端冒烟
   - offscreen 启动主窗口（注入 registry 产物）→ 选角色 → 发消息 →
     流式完成 → 切角色 → 历史保持 → 关闭无异常退出
   - 服务全缺时（只有 Mock）也要绿；任一真实服务在位时自动升级测试
5. `docs/integration_status.md`：联调清单表
   （每个槽位：负责 Agent / 状态 / 已验证项 / 遗留问题），实时维护

## 文件所有权（只能改这些）
- `src/nexus_ai/runtime/**`、`tests/integration/**`、`docs/integration_status.md`

## 并行协作约定
- 你是唯一允许"横跨多个服务模块做只读 import"的 Agent。
- 发现服务实现不符合接口契约时：**不改他们的代码**，在
  `docs/integration_status.md` 记录问题清单并通知主控。
- bootstrap.py 若与你的 registry 职责重叠：以 Agent 01 的 bootstrap 调用
  registry 的方式分工（你负责提供 API，他负责调用）。

## 验收标准
1. `pytest tests/integration` 全通过（Mock 模式）
2. 任一真实服务接入后冒烟仍绿（至少演示：真实 CharacterService + Mock 其余）
3. 应用退出码 0，无残留线程/句柄

## 交付
上述文件 + 联调清单初版 + 验收输出说明。
