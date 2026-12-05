# Agent 06：语音服务（VoiceService 实现）

## 公共背景（必读）
- 项目：Nexus AI —— Windows 桌面 AI 角色交互软件
- 技术栈：Python 3.12+；ASR 建议 faster-whisper（CTranslate2）或 Vosk（轻量离线）；
  录音 sounddevice；TTS 本期只留接口占位
- 工作区：`C:\Users\Administrator\WorkBuddy\spaces\2026_11_20_21-59-01`
- **接口契约（唯一事实源）**：`src/nexus_ai/ui/viewmodels/interfaces.py`
  —— 你要实现其中的 `VoiceService` 协议：
  - `is_available() -> bool`
  - `start_listening(on_partial, on_final, on_error) -> listen_id`
  - `stop_listening()`
  线程契约：回调可从任意线程发起（UI 用 Qt 信号 marshal）。
  UI 已有语音面板：麦克风开关、聆听状态、partial 文本实时展示、
  final 文本回填输入框——你的回调节奏要支撑这个体验
  （partial 每 300~800ms 一次，stop 或静音判定后给一次 final）。
- 参考语义：`src/nexus_ai/ui/viewmodels/mocks.py` 的 `MockVoiceService`。
- 铁律：不得修改 `src/nexus_ai/ui/**`；不得修改其他 Agent 目录；
  **识别绝不能在 GUI 线程跑**。

## 你的职责
1. `src/nexus_ai/services/voice/recorder.py`：麦克风采集
   - sounddevice InputStream，16kHz mono float32，环形缓冲
   - 简易 VAD（能量阈值 + 静音计时 ≥1.2s 判定语句结束）
   - 设备缺失/被占用时优雅降级
2. `src/nexus_ai/services/voice/asr.py`：识别后端抽象
   - `WhisperBackend`（faster-whisper，模型 small，语言 zh/en 自动）
   - `VoskBackend`（可选备选）
   - 模型缺失 → `is_available() == False` 并说明如何下载；**绝不抛异常给 UI**
3. `src/nexus_ai/services/voice/service.py`：`VoiceServiceImpl`
   - start/stop 生命周期管理（重复 start 幂等返回同一 id 或空串，语义对齐 Mock）
   - 识别流水线：采集线程 → 分段 → 后台识别 → on_partial（增量文本）
     → 语句结束 on_final
   - stop_listening 立即停止采集，已在途的识别正常收尾
4. `tests/services/voice/**`：
   - 用预置 wav（中文短句）喂识别后端，断言 final 文本非空且包含关键词
   - 无麦克风环境模拟：is_available 降级、start_listening on_error
   - 回调线程不是主线程的断言

## 文件所有权（只能改这些）
- `src/nexus_ai/services/voice/**`、`tests/voice/**`

## 并行协作约定
- 依赖较重（模型下载）：`requirements` 里把 faster-whisper 放 optional-extra
  `[project.optional-dependencies] voice = [...]`，代码里全部 lazy import。
- TTS：本期只定义 `src/nexus_ai/services/voice/tts.py` 的协议占位
  （`synthesize(text) -> Iterator[bytes]`），不实现。

## 验收标准
1. `pytest tests/voice` 全通过（CI 环境无麦克风也要绿：用合成 wav）
2. `isinstance(obj, VoiceService)` 通过
3. stop_listening < 100ms 停止采集；连续 start/stop 20 次无资源泄漏
   （线程数、句柄数稳定）

## 交付
上述文件 + 选型说明（ASR 引擎、模型体积、首字延迟预估）+ 验收输出。
