"""Local device check: a deterministic PortAudio stand-in, never real hardware."""
from array import array
from threading import Event
import sys

import pytest


class Devices:
    class CallbackStop(Exception):
        pass

    class CallbackAbort(Exception):
        pass

    def __init__(self):
        self.cancel = Event()
        self.signal = array('h', [-6000, 6000] * 24).tobytes()
        self.played = bytearray()
        self.opened = []
        self.closed = []
        self.aborted = []
        self.fail = self.interrupt = self.stall = None

    def query_devices(self, *, kind):
        assert kind == 'input'
        return {'default_samplerate': 48000}

    def RawInputStream(self, **kw):
        return self.stream('input', kw)

    def RawOutputStream(self, **kw):
        return self.stream('output', kw)

    def stream(self, kind, kw):
        assert kw['samplerate'] == 48000 and kw['channels'] == 1 and kw['dtype'] == 'int16'
        if self.fail == kind:
            raise OSError('unavailable')
        self.opened.append(kind)
        devices = self

        class Stream:
            def start(self):
                frames = 960
                for i in range(200):
                    if devices.stall == kind:
                        return
                    if devices.interrupt == kind and i == 2:
                        devices.cancel.set()
                    block = (devices.signal * 20 if kind == 'input' else bytearray(2 * frames))
                    try:
                        kw['callback'](block, frames, None, False)
                    except devices.CallbackAbort:
                        kw['finished_callback']()
                        return
                    except devices.CallbackStop:
                        if kind == 'output':
                            devices.played.extend(block)
                        kw['finished_callback']()
                        return
                    if kind == 'output':
                        devices.played.extend(block)
                pytest.fail('unbounded callback')

            def abort(self):
                devices.aborted.append(kind)

            def close(self):
                devices.closed.append(kind)

        return Stream()


@pytest.fixture
def devices(monkeypatch):
    fake = Devices()
    monkeypatch.setitem(sys.modules, 'sounddevice', fake)
    return fake


def run(devices):
    from nexus_ai.services.voice.device_check import run_device_check

    stages, levels = [], []
    result = run_device_check(devices.cancel, stages.append, levels.append)
    assert set(result) == {'status', 'message'}
    assert any('\u4e00' <= ch <= '\u9fff' for ch in result['message'])
    assert devices.closed == devices.opened
    return result['status'], stages, levels


def test_replays_exactly_three_seconds_and_reports_levels(devices):
    status, stages, levels = run(devices)
    assert (status, stages) == ('played', ['recording', 'playing'])
    assert levels and all(0 <= v <= 1 for v in levels) and max(levels) > 0
    assert devices.played == devices.signal * 3000


@pytest.mark.parametrize('signal', [[0, 0], [-12, 12], [5000, 5000]])
def test_quiet_or_dc_never_opens_output(devices, signal):
    devices.signal = array('h', signal * 24).tobytes()
    assert run(devices)[:2] == ('quiet', ['recording'])
    assert devices.opened == ['input']


@pytest.mark.parametrize('side', ['input', 'output'])
def test_missing_device_is_actionable(devices, side):
    devices.fail = side
    assert run(devices)[0] == 'error'
    assert not devices.played


@pytest.mark.parametrize('side', ['input', 'output'])
def test_cancel_during_stream_aborts_and_closes(devices, side):
    devices.interrupt = side
    assert run(devices)[0] == 'cancelled'
    assert side in devices.aborted
    assert len(devices.played) <= 2 * 960 * 2


def test_pre_cancel_never_opens_device(devices):
    devices.cancel.set()
    assert run(devices)[:2] == ('cancelled', [])
    assert not devices.opened


@pytest.mark.parametrize('side', ['input', 'output'])
def test_stalled_device_times_out_and_releases_stream(devices, monkeypatch, side):
    from nexus_ai.services.voice import device_check

    devices.stall = side
    monkeypatch.setattr(device_check, '_TIMEOUT', 0.01)
    assert run(devices)[0] == 'error'
    assert devices.aborted == [side]


def test_optional_audio_dependency_missing(devices, monkeypatch):
    monkeypatch.setitem(sys.modules, 'sounddevice', None)
    assert run(devices)[0] == 'error'
    assert not devices.opened


