# 语音服务（VoiceService）技术说明

| 项目 | 内容 |
| --- | --- |
| 模块 | `nexus_ai.services.voice` |
| 责任角色 | Agent 06 · 语音服务 |
| 契约来源 | `src/nexus_ai/ui/viewmodels/interfaces.py` 的 `VoiceService` 协议（唯一事实源） |
| 状态 | 可运行、CI 无麦克风无模型依赖时全绿 |

## 1. 选型说明

### ASR 引擎：Streaming Paraformer（首选） + Vosk / faster-whisper（备选）

| 维度 | Streaming Paraformer Bilingual | Vosk `small-cn` | faster-whisper `small` |
| --- | --- | --- | --- |
| 模型体积 | ~237MB（int8，需手动下载解压） | ~45MB（需手动下载解压） | ~460MB（int8，首次使用自动下载） |
| 语种 | 中英双语（含部分方言） | 单语（中文小模型） | zh/en 自动检测 |
| 流式 partial | 原生流式 `OnlineStream` | 原生流式 `PartialResult` | 需整段重识别 |
| 首字延迟 | 本地实测 3.3s 中文约 0.66s | 约 2–3s（旧实现更慢） | CPU(int8) 首段 ~1–2.5s |
| 依赖 | `pip install sherpa-onnx` | `pip install vosk` | `pip install faster-whisper` |

`create_default_backend()` 默认先探测 Streaming Paraformer，不可用再探测
Vosk、faster-whisper；设置 `voice.asr_backend` 可在
`paraformer` / `vosk` / `whisper` 之间切换，下一次开始语音对话生效。

**依赖声明（已同步到项目根 `pyproject.toml` 的 `[project.optional-dependencies].voice`）**：

```toml
[project.optional-dependencies]
voice = [
    "sounddevice>=0.4.6",   # 麦克风采集
    "sherpa-onnx>=2.0",     # Streaming Paraformer（首选）
    "vosk>=0.3.45",         # 离线识别（备选）
    "faster-whisper>=1.0",  # 离线识别（备选）
    "numpy>=1.26",
    "pyttsx3>=2.90",        # TTS 备选（系统 SAPI 引擎已够用）
]
```

代码内全部懒加载：未安装任何依赖时模块可正常 import，`is_available()` 返回
`(False, 安装指引)`，绝不抛异常给 UI。

### 模型放在哪

模型是**共享资产**，查找顺序（`asr_model_dirs()`）：

1. `NEXUS_ASR_MODEL_DIR` 显式指定；
2. 当前数据目录下的 `cache/models/asr`（`NEXUS_AI_HOME` 可重定向）；
3. **默认用户目录**下的 `cache/models/asr`（忽略 `NEXUS_AI_HOME`）。

第 3 条很重要：测试用 `NEXUS_AI_HOME` 隔离出临时目录后，那里当然没有模型，
真实引擎联调若只认第 2 条就会误判成"没装引擎"。模型也不该跟着每个隔离
目录重新下载一次。

Vosk 的模型目录名带版本号也没关系（`vosk-model-small-cn-0.22`）——
代码会自己在模型目录里找任意 `vosk-model*` 子目录。
Streaming Paraformer 默认找
`sherpa-onnx-streaming-paraformer-bilingual-zh-en`，也兼容带版本号的
`sherpa-onnx-streaming-paraformer*` 目录。

### TTS

**已实现**（v0.2.3 起接进真实链路）：

| 后端 | 依赖 | 说明 |
| --- | --- | --- |
| `SapiTTSBackend` | 无（Windows 自带） | 经 PowerShell 调 `System.Speech`，输出 WAV 字节；系统里有中文语音（"Microsoft Huihui Desktop"） |
| `Pyttsx3Backend` | `pip install pyttsx3` | 可选备选 |
| `ModelTTSBackend` | `httpx`（已有） | **接入自己的语音模型**：`POST /v1/audio/speech`（OpenAI 兼容，Kokoro / GPT-SoVITS / CosyVoice / OpenAI 均可） |

后端选择由设置 `voice.tts_backend`（`system` / `model`）决定，
`create_tts_from_settings()` 负责构造；`VoiceServiceImpl.attach_settings()`
把设置接进来，`refresh_tts()` 让改完设置**立刻生效**（不用重启）。

`ModelTTSBackend` 的几个约定：

* 默认请求 `response_format=wav`——播放层只解析 16bit WAV；返回 MP3 会报
  "请把服务端 response_format 设为 wav"，而不是静默无声；
* `rate`（-10~10）映射成 `speed`（0.5~1.5），模型接口没有音量参数，
  音量由客户端缩放 PCM（`audio_utils.apply_wav_volume`）；
* HTTP 错误会保留服务端原话，并对 401 / 404 / 422 / 5xx 给出可操作提示；
* 选了「模型服务」但地址没填时**不会**偷偷退回 SAPI（否则用户会以为模型生效了）。

#### 本机的 Qwen3-TTS（`C:\AI\TTS`）

用户自己准备的语音模型，已经按 OpenAI 兼容协议包成服务接进来了：

| 位置 | 作用 |
| --- | --- |
| `C:\AI\TTS\server.py` | 服务端：`/v1/models`、`/v1/audio/voices`、`/v1/audio/speech`、`/v1/unload`、`/v1/health` |
| `C:\AI\TTS\voices.json` | 音色登记：每条决定用哪个检查点、怎么用 |
| `C:\AI\TTS\start_server.bat` | 手动启动（也可以让 Nexus 自动拉起） |

Nexus 侧新增了「**本地语音服务启动命令**」设置项（`voice.tts_local_server`）：
朗读时连不上，就按这条命令在**后台无窗口**拉起服务，等它就绪后重试；
退出时把**自己拉起的**服务停掉（用户自己启动的不动）。

服务端的两个硬约束（实测踩过的坑）：

* **克隆路径必须 bfloat16**——fp16 会在 `torch.multinomial` 触发
  device-side assert；VoiceDesign 路径反而 fp16 正常（bf16 在 Turing 上慢一倍）。
  所以服务端按模式选精度（`MODE_DTYPES`）。
* **8GB 显存上聊天模型与 TTS 模型不能同时常驻**——服务端会先看可用显存：
  够就**保留**聊天模型（不动它，聊天就不用重新加载），不够才请 Ollama 让位
  （`/api/generate` + `keep_alive: 0`，实测 Ollama 会同时常驻多个模型），
  并等显存真正空出来；空闲 20 秒后自动卸载自己的模型，把显存还给聊天模型。

播放由 `player.py` 负责（`SoundDevicePlayer` → `WinSoundPlayer` → `NullPlayer` 三级降级）。
长文本按标点切句，**边合成边出声**；新一次朗读会打断上一段（barge-in）。

「设置 → 语音交互 → 自动朗读回复」开关已生效：回复落地后由装配层
（`MainWindow._on_reply_finished`）调用 `VoiceService.speak`，
朗读失败会在状态栏给出原因（而不是静默失败）。

## 2. 架构与线程模型

```
音频回调(PortAudio 线程, 只做拷贝入队)
   → queue → 流水线线程(唯一) → EnergyVAD + UtteranceSegmenter
        → 说话中每 ≥0.3s 新音频且 ≥partial_interval → backend.partial → on_partial
        → 静音 0.8s / 超长 15s → backend.transcribe_segment → on_final
        → 设备/后端异常 → on_error（后台线程投递）
```

* **识别绝不在 GUI 线程**：所有回调与识别都在后台线程；UI 按契约用 Qt 信号 marshal。
* **stop_listening < 100ms**：立即停流 + 投递哨兵，不 join 不等待；已在途识别由
  流水线线程收尾（`_finalize_pending`），final 照常送达。
* **幂等语义**（对齐 `MockVoiceService`）：已在聆听时 `start_listening` 返回 `""`。
* **资源不泄漏**：每次聆听一个流水线线程，结束后自清理（`pending_sessions()` 可观测）；
  测试覆盖连续 20 次 start/stop 线程数稳定。
* **竞态防护**：stop 后流水线等待哨兵（最长 1s 宽限）再收尾退出，避免
  「队列瞬时为空 → 提前退出丢失 final」。

## 3. 关键参数（`RecorderConfig`）

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| sample_rate / dtype | 16kHz / float32 mono | 契约要求 |
| frame_ms | 30（480 样本） | 采集帧粒度 |
| silence_threshold | RMS 0.015 | 能量 VAD 阈值 |
| silence_duration_s | 0.8 | 静音判段（Service 默认） |
| max_utterance_s | 15 | 超长强制切分 |
| partial_interval_s（Service） | 0.3 | partial 节奏，落在契约 300–800ms 窗口 |

## 4. 优雅降级矩阵

| 场景 | 行为 |
| --- | --- |
| 未装 sounddevice/PortAudio | `is_available()=False`，`start_listening` 返回 `""` 并异步 `on_error("请执行: pip install sounddevice …")` |
| 无麦克风 / 设备被占用 | 同上，`RecorderUnavailableError` 转为 `on_error` |
| 未装 faster-whisper / vosk | `availability()` 给出安装/下载指引（含模型体积与放置路径） |
| 识别过程抛异常 | 捕获为空文本，绝不冒泡到 UI |
| 重复 `start_listening` | 返回 `""`，不重复启动（对齐 Mock） |

## 5. 文件清单与所有权

```
src/nexus_ai/services/voice/    # 本 Agent 全部源码
├── __init__.py     # 对外导出
├── recorder.py     # 采集 + 能量 VAD + 分段 + 设备探测（sounddevice 懒加载）
├── asr.py          # ASRBackend 协议 + Whisper/Vosk 后端 + 默认后端选择
├── service.py      # VoiceServiceImpl（UI 契约实现）
├── tts.py          # TTS 协议占位
├── audio_utils.py  # 纯 Python PCM/WAV 工具（无 numpy）
└── README.md       # 本文档
tests/voice/        # 本 Agent 全部测试
├── conftest.py     # src 路径注入
├── support.py      # 合成音频、ScriptedBackend、SyntheticRecorder、回调收集器
├── test_recorder.py
├── test_asr.py
├── test_service.py
├── test_pipeline.py
└── test_real_asr.py  # 真实引擎联调，缺依赖时 skip 并给出下载指引
```

## 6. 运行与验收

```bash
pytest tests/voice -v
```

验收输出（CI 无麦克风、无模型环境）：

- 33 passed, 1 skipped（真实引擎联调，附安装指引）
- `isinstance(impl, VoiceService)` 通过（runtime_checkable 协议校验）
- `stop_listening` 实测 <10ms（断言 <100ms）
- 连续 20 次 start/stop：`wait_idle` 全部退出，线程数回到基线（断言无泄漏）
- 回调线程断言：全部回调线程 id ≠ 主线程 id
- partial 节奏断言：说话期间按配置间隔持续投递；静音 0.8s 或 stop 后给一次 final

真实引擎联调：`pip install faster-whisper` 后 `pytest tests/voice/test_real_asr.py`
自动启用（合成 WAV → 真实识别，断言 final 非空）。

## 7. 已知限制与后续

- Whisper 的 partial 为整段重识别，长语句下成本上升；后续可换 Vosk 原生流式或
  whisper-streaming 方案（接口不变，仅换 `ASRBackend.partial` 实现）。
- 能量 VAD 对噪声环境敏感；可替换为 silero-vad（保持 `EnergyVAD` 接口形状）。
- 环形缓冲目前用于回溯/调试，尚未用于断句重识别。
