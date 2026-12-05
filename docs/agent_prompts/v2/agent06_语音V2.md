# Agent 06（你，语音服务）：VAD 打断 + 自动朗读闭环

## 公共背景

- 工作区：`C:\Users\Administrator\WorkBuddy\spaces\2026_11_20_21-59-01`
- **V0.1 已完成**：`services/voice/`（ASR: vosk/whisper 后端、录音器、TTS 后端、VoiceServiceImpl）
- **注意**：`services/voice/__init__.py` **没有 `create_voice_service` 工厂**，现在靠
  `bootstrap.py` 的类探测才接上。本期请补工厂。
- UI 侧已有 `widgets/voice_panel.py`（语音面板）与 `voice.enabled` / `voice.auto_tts` 设置项

## 你的文件所有权

- `src/nexus_ai/services/voice/**`
- `tests/voice/**`

**禁止**：改 `ui/**`、`db/**`、`services/chat/**`

## 本期职责

### 1. VAD（语音活动检测）

新建 `services/voice/vad.py`：

```python
class VAD:
    """轻量能量+过零率 VAD，不引入额外模型依赖。

    为什么不用 webrtcvad：它需要编译扩展、Windows 上常装不上，
    而"能不能一次装成功"决定新用户会不会在第一分钟放弃。
    纯 numpy（甚至纯标准库）实现足够区分"在说话 / 没说话"。
    """

    def __init__(self, *, threshold: float = 0.02,
                 min_speech_frames: int = 3,
                 silence_frames: int = 8) -> None: ...

    def feed(self, frame: bytes) -> str:
        """喂一帧 16kHz/mono/int16 PCM。

        返回 'silence' | 'speech_start' | 'speech' | 'speech_end'。
        迟滞设计：连续 min_speech_frames 帧超阈值才算 speech_start，
        连续 silence_frames 帧低于阈值才算 speech_end（避免爆破音误触发）。
        """

    def reset(self) -> None: ...
```

### 2. 自动朗读（TTS 闭环）

`VoiceServiceImpl` 增加：

```python
def speak(self, text: str, *, on_done=None, on_error=None) -> str:
    """朗读一段文本，返回 speak_id。

    要求：
      - 长文本按标点切句，**边合成边播放**，不要等全部合成完
      - 新 speak() 调用会**打断**正在播放的上一段（barge-in）
      - 播放期间 is_speaking 为 True，UI 据此显示状态
    """

def stop_speaking(self) -> None: ...

@property
def is_speaking(self) -> bool: ...
```

### 3. 语音输入闭环（VAD 自动断句）

`start_listening` 增强：
- 开启 VAD 后，**静音 1.2 秒自动结束录音并提交识别**，无需用户手动点停止
- 最长录音 60 秒硬上限（防止忘记关）
- 录音过程中通过 `on_partial` 给出实时音量/状态提示（如 `"..."` 累积）

**回调契约不变**（`on_partial` / `on_final` / `on_error`），不得改签名。

### 4. 优雅降级（这条决定能不能装得上）

- `sounddevice` 未安装 → `is_available()` 返回 False，**不抛异常**
- ASR 模型文件不存在 → `start_listening` 立即调 `on_error("未找到语音识别模型…")`，
  并在返回值里给出可操作的提示（去哪下载、放哪个目录）
- TTS 后端不可用 → `speak()` 立即调 `on_error`，不阻塞

**验收要求**：在没装 `sounddevice` 的环境里，`import nexus_ai.services.voice`
必须成功，`create_voice_service()` 必须成功，`is_available()` 返回 False。

### 5. 补工厂

```python
def create_voice_service() -> VoiceServiceImpl:
    """零参工厂，供 runtime.registry 与 bootstrap 探测。"""
```

## 验收标准

```bash
pytest tests/voice -q

# 无音频设备环境下的降级（重要）
python -c "
from nexus_ai.services.voice import create_voice_service
s = create_voice_service()
print('available:', s.is_available())
try:
    s.start_listening(lambda t: None, lambda t: None, lambda e: print('err:', e))
except Exception as e:
    print('不应抛异常，实际:', type(e).__name__, e)
"

# VAD 行为验证
python -c "
from nexus_ai.services.voice.vad import VAD
import struct
v = VAD()
silence = struct.pack('<1600h', *([0]*1600))
loud = struct.pack('<1600h', *([8000]*1600))
for _ in range(10): v.feed(silence)
print([v.feed(loud) for _ in range(5)])   # 应出现 speech_start/speech
print([v.feed(silence) for _ in range(12)])  # 应出现 speech_end
"
```

## 禁止事项

- ❌ 不要引入需要编译的 C 扩展（`webrtcvad`、`pyaudio` 之类）作为**必需**依赖
- ❌ 不要在没有音频设备时抛异常（必须降级为 `is_available()=False`）
- ❌ 不要在 UI 线程阻塞播放/录音
- ❌ 不要改 `start_listening` 的回调签名（UI 已按此实现）
- ❌ 不要把模型文件路径硬编码（用 `core.config.get_app_paths()`）
- ❌ 交付时 `pytest tests/voice` 不得有 fail（现在是 10 failed，属于 V0.1 遗留，本期必须清零）
