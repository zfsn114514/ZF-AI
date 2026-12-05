# Agent 10：质量保障与打包发布

## 公共背景（必读）
- 项目：Nexus AI —— Windows 桌面 AI 角色交互软件
- 技术栈：Python 3.12+，PySide6 6.12，Qt Widgets，qasync，SQLite，pytest
- 工作区：`C:\Users\Administrator\WorkBuddy\spaces\2026_11_20_21-59-01`
- 已完成：UI 层（27 项测试）；其他 Agent 并行开发业务层（db/角色/聊天/
  Provider/语音/设置/集成装配）
- **接口契约（唯一事实源）**：`src/nexus_ai/ui/viewmodels/interfaces.py`
- 铁律：不得修改 `src/nexus_ai/ui/**` 与其他 Agent 的业务目录；
  你以只读视角审查全局，产出报告与独立的工具/脚本/文档

## 你的文件所有权（只能改这些）
- `tests/perf/**`、`tests/audit/**`（审查用测试）
- `tools/**`、`packaging/**`
- `docs/quality_report.md`、`docs/release_notes.md`

## 职责
### A. 质量审查（只读 + 独立测试）
1. **线程安全审查**：扫描所有 `threading` / `QThread` / 回调注册点，
   检查：回调是否可能打穿已销毁 QObject、锁的粒度、
   Qt 信号跨线程是否依赖自动队列连接。产出问题清单（文件:行号 + 建议）
2. **资源泄漏检查**：线程池、音频流、HTTP 连接、文件句柄、定时器的关闭路径
3. **契约一致性**：校验各服务实现与 interfaces.py 协议签名一致
   （runtime_checkable + inspect.signature 对比），写成可重复运行的
   `tests/audit/test_contracts.py`
4. `tests/perf/**` 性能基准：
   - 冷启动到窗口可用 < 2s
   - 流式首字延迟 < 800ms（Mock 模式不计）
   - 1 万条消息历史加载 < 500ms；内存峰值记录
   基准用 Mock/合成数据，不依赖真实网络

### B. 打包发布
1. `packaging/`：
   - PyInstaller spec（onedir，含 PySide6 必要插件，排除测试/文档）
   - 应用图标（生成一个简洁的 "N" 图标 .ico，可用 Pillow 绘制）
   - 版本单源：从 `nexus_ai/__init__.py` 的 `__version__` 读取
2. `tools/build_release.py`：一键构建脚本（跑全部测试 → 打包 → 产出
   `dist/NexusAI-<版本>/`）+ `tools/check_env.py`（环境自检：Python 版本、
   依赖、字体、模型目录）
3. `docs/release_notes.md`：v0.1.0 发布说明（功能清单、已知问题、构建步骤）
4. 冒烟验收打包产物：dist 目录直接运行 exe，窗口可用、
   发送一条 Mock 消息正常流式

## 验收标准
1. `pytest tests/audit tests/perf` 全通过（perf 有明确的量化断言）
2. `python tools/build_release.py` 产出可运行的 dist 包（本机验证）
3. `docs/quality_report.md`：按模块列出问题（严重度/位置/建议），
   **只报告不修改他人代码**

## 交付
上述文件 + quality_report + release_notes + 打包产物路径与验证截图。
