"""模型占用闸门（ModelUsageGate）。

背景：聊天窗口与**实时语音会话**共用同一个 ``ChatService`` → 同一条 HTTP
客户端链路。本地模型（Ollama / LM Studio）同一时刻只能加载一份权重，两个
任务同时跑会各加载一份，8GB 显存的机器直接显存不足——这正是用户提出的
"语音功能不能挤占聊天模型的资源"。

闸门规则：

* 本机地址（127.0.0.1 / localhost / ::1）→ 并发上限 1，后来者排队；
* 云端地址 → 并发上限 4（基本不排队）；
* 排队超时抛 ``ResourceBusyError``；
* 全进程共用一个实例（``global_model_gate``）。
"""
from __future__ import annotations

import threading
import time

import pytest

from nexus_ai.services.providers.resource import (
    ModelUsageGate,
    ResourceBusyError,
    global_model_gate,
)

LOCAL = "http://127.0.0.1:11434/v1"
LOCAL_OTHER_PATH = "http://127.0.0.1:11434/api/v1"
CLOUD = "https://api.example.com/v1"


class TestLocalIsExclusive:
    def test_second_acquire_blocks_until_release(self):
        gate = ModelUsageGate()
        first = gate.acquire(LOCAL, "m1")
        assert first is not None

        acquired = threading.Event()

        def worker():
            lease = gate.acquire(LOCAL, "m2", timeout=5.0)
            if lease is not None:
                acquired.set()
                gate.release(lease)

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        # 第二个任务必须等第一个释放
        assert not acquired.wait(timeout=0.4), "本地模型没有互斥，第二个任务直接进去了"
        gate.release(first)
        assert acquired.wait(timeout=5.0), "释放后第二个任务应立刻拿到名额"
        thread.join(timeout=5)

    def test_same_server_different_path_is_same_resource(self):
        """同一个服务的不同路径是同一份权重，不能并发。"""
        gate = ModelUsageGate()
        first = gate.acquire(LOCAL, "m1")
        assert gate.is_busy(LOCAL_OTHER_PATH) is True
        with pytest.raises(ResourceBusyError):
            gate.acquire(LOCAL_OTHER_PATH, "m2", timeout=0.2)
        gate.release(first)

    def test_timeout_raises(self):
        gate = ModelUsageGate()
        lease = gate.acquire(LOCAL, "m1")
        started = time.monotonic()
        with pytest.raises(ResourceBusyError):
            gate.acquire(LOCAL, "m2", timeout=0.3)
        assert time.monotonic() - started >= 0.25
        gate.release(lease)


class TestCloudIsNotThrottled:
    def test_cloud_allows_concurrent(self):
        gate = ModelUsageGate()
        a = gate.acquire(CLOUD, "m1")
        b = gate.acquire(CLOUD, "m2")
        assert a is not None and b is not None
        gate.release(a)
        gate.release(b)

    def test_different_servers_do_not_block_each_other(self):
        gate = ModelUsageGate()
        a = gate.acquire("http://127.0.0.1:11434/v1", "m1")
        b = gate.acquire("http://127.0.0.1:1234/v1", "m2")
        assert a is not None and b is not None
        gate.release(a)
        gate.release(b)


class TestContract:
    def test_empty_url_needs_no_lease(self):
        gate = ModelUsageGate()
        assert gate.acquire("", "m1") is None

    def test_release_is_idempotent(self):
        gate = ModelUsageGate()
        lease = gate.acquire(LOCAL, "m1")
        gate.release(lease)
        gate.release(lease)
        assert gate.is_busy(LOCAL) is False

    def test_status_reports_holders(self):
        gate = ModelUsageGate()
        lease = gate.acquire(LOCAL, "m1", holder="chat")
        status = gate.status()
        # 状态按"同一台服务器"归一后的键统计（忽略路径）
        assert status["holders"]["127.0.0.1:11434"][0]["holder"] == "chat"
        assert status["waiting"] == 0
        gate.release(lease)

    def test_global_gate_is_shared(self):
        assert global_model_gate() is global_model_gate()
