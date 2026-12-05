# Agent 10（你，质量与打包）：全量测试 + 打包 + 性能基线

## 公共背景

- 工作区：`C:\Users\Administrator\WorkBuddy\spaces\2026_11_20_21-59-01`
- V0.1 交付时：`tests/core tests/ui` 133 passed，`tests/services/chat` 与
  `tests/services/providers` 有 10 failed（取消/超时用例），`tests/voice` 有 10 failed
- V0.2 有 6 个 Agent 在并行加功能，**你的职责是让"所有人一起交付"这件事可控**

## 你的文件所有权

- `pyproject.toml`、`requirements*.txt`、`packaging/**`、`tools/**`
- `tests/conftest.py`、`tests/qa/**`（新建）
- `docs/QA_REPORT.md`
- `.github/workflows/**`（若有）

**禁止**：改 `src/**`。发现问题记进 `docs/QA_REPORT.md` 并通知对应 Agent。

## 本期职责

### 1. 建立"一次跑全部"的可靠入口

现状痛点：`pytest` 全量跑会因 `tests/voice` 收集错误而整体失败；
`%TEMP%` 清理会被安全策略拦截；多 Agent 并行时测试互相污染数据目录。

要求：
- `pyproject.toml` 的 pytest 配置增加：
  ```toml
  addopts = "-q --basetemp=.pytest_tmp"          # 固定临时目录，避免 %TEMP% 权限问题
  ```
- `tests/conftest.py` 提供**全局隔离夹具**（autouse）：
  ```python
  @pytest.fixture(autouse=True)
  def _isolated_home(tmp_path, monkeypatch):
      """每个测试独占数据目录，杜绝并行跑测试时互相覆盖。"""
      monkeypatch.setenv("NEXUS_AI_HOME", str(tmp_path / "home"))
  ```
- 收集阶段的 ImportError 不得让整个 session 中断：
  用 `collect_ignore_glob` 或在 `conftest.py` 里做条件跳过，
  **并在报告里明确列出"哪些目录被跳过、为什么"**——不要静默吞掉。

### 2. 分目录基线（每类都要能单独跑绿）

写 `tools/run_tests.py`，支持：

```bash
python tools/run_tests.py --suite core
python tools/run_tests.py --suite ui
python tools/run_tests.py --suite memory
python tools/run_tests.py --suite all      # 汇总，输出每套结果表格
```

输出格式：

```
套件            通过   跳过   失败   耗时
core            58     0      0      4.2s
ui              75     1      0      8.1s
memory          38     0      0      1.3s
...
合计            171    1      0      13.6s
```

### 3. 性能基线（可量化，不靠感觉）

`tests/qa/test_performance.py`：

| 指标 | 阈值 | 怎么测 |
| --- | --- | --- |
| 应用冷启动到窗口可见 | < 3.0s | 计时 `create_main_window` |
| 切换页面（7 个页面逐个切） | 每页 < 100ms | `QTest.qWait` + 计时 |
| 记忆列表渲染 200 条 | < 200ms | 构造 200 条后 `_render_memories` |
| 单次记忆查询 | < 10ms | 1000 条库上 `list_memories` |
| 装配 11 个槽位 | < 1.5s | `build_services()` 计时 |
| 退出无残留线程 | 0 个非 daemon 线程 | `shutdown_services()` 后 `threading.enumerate()` |

超阈值**不 fail**（CI 机器性能不可控），但**打印警告并按 1.5 倍容差 fail**，
同时写入报告。

### 4. 打包

- `pyproject.toml` 的 `dynamic version` 从 `nexus_ai.__version__` 读，版本号升到 `0.2.0`
- `python -m build` 产出 wheel + sdist
- 验证：在**干净虚拟环境**里 `pip install dist/*.whl` 后
  `python -c "import nexus_ai; print(nexus_ai.__version__)"` 能跑
- 可选：`packaging/build_exe.py`（PyInstaller spec），产出一个能双击的 exe。
  **如果 PyInstaller 装不上或体积失控，明确在报告里写"未完成 + 原因"，不要留半成品。**

### 5. QA 报告

`docs/QA_REPORT.md`，每期更新：

```markdown
# V0.2 QA 报告（日期）

## 总览
| 套件 | 通过 | 跳过 | 失败 |
## 失败清单（按 Agent 归因）
| 测试 | 归因 Agent | 现象 | 建议 |
## 性能实测
| 指标 | 实测 | 阈值 | 结论 |
## 未覆盖风险
- ...
## 打包产物
- dist/nexus_ai-0.2.0-py3-none-any.whl (xxx KB)
```

**失败清单必须归因到具体 Agent**，这是让并行开发收敛的关键。

### 6. 依赖声明审计

检查 `pyproject.toml` 的 extra 分组是否覆盖所有可选依赖：

```toml
[project.optional-dependencies]
dev  = ["pytest", "pytest-qt", "pytest-asyncio", "pytest-cov"]
http = ["httpx"]
voice = ["sounddevice", "numpy", "vosk", "pyttsx3"]
build = ["setuptools", "wheel", "build"]
```

**要求**：核心依赖（`PySide6`, `qasync`）之外，任何 `import` 了但没声明的包
都必须补进去，否则新用户装完就崩。

## 验收标准

```bash
python tools/run_tests.py --suite all     # 输出表格，失败数为 0
python -m build                           # 产出 dist/*.whl
```

## 禁止事项

- ❌ 不要改 `src/**` 下的任何代码来"让测试通过"
- ❌ 不要删除或跳过失败的测试来伪造绿（跳过必须有注释说明原因）
- ❌ 不要放宽性能阈值来通过（超阈值就如实报告）
- ❌ 不要在报告里写"基本可用""大致正常"这类模糊结论——要么有数字，要么写未测
- ❌ 不要交付无法安装的 wheel
