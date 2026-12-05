"""Three-second, process-local loopback. Call from a worker, not the GUI thread."""
from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable

_SECONDS = 3
_TIMEOUT = _SECONDS + 3


def run_device_check(cancel: threading.Event, stage: Callable[[str], None],
                     level: Callable[[float], None]) -> dict:
    """Record and replay default-device PCM; only status and a message escape."""
    phase = 'recording'

    def notify(value):
        nonlocal phase
        phase = value
        stage(value)

    cancelled = {'status': 'cancelled', 'message': '已取消设备自检。'}
    if cancel.is_set():
        return cancelled
    try:
        status = _check(cancel, notify, level)
    except ImportError:
        return {'status': 'error', 'message': '缺少本地音频组件，请检查 sounddevice 和 PortAudio。'}
    except Exception:
        if cancel.is_set():
            return cancelled
        message = ('无法完成录音，请检查默认麦克风、系统权限和设备占用情况。' if phase == 'recording'
                   else '无法完成回放，请检查默认扬声器或耳机及其音频格式。')
        return {'status': 'error', 'message': message}
    if cancel.is_set():
        return cancelled
    if status == 'quiet':
        return {'status': 'quiet', 'message': '声音太小，未回放。请靠近麦克风说话后重试。'}
    return {'status': 'played', 'message': '回放结束。请确认是否听到了刚才的声音。'}


def _check(cancel, stage, level):
    import sounddevice as sd

    rate = int(sd.query_devices(kind='input')['default_samplerate'])
    if not 8000 <= rate <= 384000:
        raise ValueError('invalid device rate')
    pcm = bytearray(rate * _SECONDS * 2)
    pos = 0
    meter = 0.0
    audible_frames = 0

    def capture(block, frames, timing, status):
        nonlocal pos, meter, audible_frames
        if cancel.is_set() or status:
            raise sd.CallbackAbort
        n = min(frames * 2, len(pcm) - pos)
        data = memoryview(block).cast('B')[:n]
        pcm[pos:pos + n] = data
        pos += n
        samples = data.cast('h')
        if samples:
            mean = sum(samples) / len(samples)
            variance = sum(x*x for x in samples) / len(samples) - mean*mean
            meter = min(1.0, math.sqrt(max(0.0, variance)) / 32768)
            if meter >= 0.005:  # AC RMS: ignore DC bias and a low noise floor.
                audible_frames += len(samples)
        if pos == len(pcm):
            raise sd.CallbackStop

    def playback(block, frames, timing, status):
        nonlocal pos
        block = memoryview(block).cast('B')
        if cancel.is_set() or status:
            block[:] = bytes(len(block))
            raise sd.CallbackAbort
        n = min(frames * 2, len(pcm) - pos)
        block[:n] = memoryview(pcm)[pos:pos+n]
        if n < len(block):
            block[n:] = bytes(len(block) - n)
        pos += n
        if pos == len(pcm):
            raise sd.CallbackStop

    def stream(factory, callback, phase):
        done = threading.Event()
        if cancel.is_set():
            raise InterruptedError
        stage(phase)
        if cancel.is_set():
            raise InterruptedError
        audio = factory(samplerate=rate, channels=1, dtype='int16',
                        blocksize=rate // 50, callback=callback, finished_callback=done.set)
        try:
            deadline = time.monotonic() + _TIMEOUT
            if cancel.is_set():
                raise InterruptedError
            audio.start()
            while True:
                finished = done.wait(0.04)
                if cancel.is_set():
                    raise InterruptedError
                if phase == 'recording':
                    level(meter)
                if finished:
                    if pos != len(pcm):
                        raise OSError('incomplete stream')
                    break
                if time.monotonic() >= deadline:
                    raise TimeoutError
        except Exception:
            audio.abort()
            raise
        finally:
            audio.close()

    stream(sd.RawInputStream, capture, 'recording')
    if audible_frames < rate // 10:  # Reject isolated transients under 100 ms.
        return 'quiet'
    pos = 0
    stream(sd.RawOutputStream, playback, 'playing')
    return 'played'
