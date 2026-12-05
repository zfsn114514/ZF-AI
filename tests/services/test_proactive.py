"""主动消息服务：沉默判定 / 追问链 / 开关 / 免打扰 / 每日上限。"""
from __future__ import annotations

from datetime import datetime

from nexus_ai.core.models import ChatMessage
from nexus_ai.services.proactive import ProactiveService, in_quiet_hours

DAY = datetime(2026, 11, 29, 12, 0)
MIN = 60.0


class _Settings:
    def __init__(self, **values):
        self.values = {
            "proactive.enabled": True,
            "proactive.idle_minutes": 45,
            "proactive.followup_minutes": 12,
            "proactive.max_nudges": 2,
            "proactive.max_per_day": 3,
            "proactive.quiet_hours": "",
        }
        self.values.update(values)

    def get(self, key, default=None):
        return self.values.get(key, default)


class _Character:
    def __init__(self, cid="c1"):
        self.id = cid


class _Characters:
    def __init__(self, ids=("c1",)):
        self.ids = list(ids)

    def list_characters(self):
        return [_Character(i) for i in self.ids]


class _Chat:
    def __init__(self, history_ids=("c1",), fail=False):
        self.history_ids = set(history_ids)
        self.calls: list[dict] = []
        self.fail = fail
        self.activity: dict[str, float] = {}

    def get_history(self, cid):
        if cid not in self.history_ids:
            return []
        return [
            ChatMessage(id="u1", role="user", content="在吗"),
            ChatMessage(id="a1", role="assistant", content="在的"),
        ]

    def last_user_activity(self, cid):
        return self.activity.get(cid)

    def generate_unsolicited(self, cid, *, attempt, silence_minutes, sent_before, cancel_check=None):
        self.calls.append(
            {"cid": cid, "attempt": attempt, "silence": silence_minutes, "before": sent_before}
        )
        if self.fail:
            return None
        return ChatMessage(id=f"n{len(self.calls)}", role="assistant", content="我来找你啦")


def _service(chat=None, settings=None, on_message=None, clock=lambda: 0.0):
    chat = chat or _Chat()
    service = ProactiveService(
        chat,
        _Characters(),
        settings or _Settings(),
        on_message=on_message,
        interval=9999,
        clock=clock,
    )
    return service, chat


def test_disabled_does_nothing() -> None:
    service, chat = _service(settings=_Settings(**{"proactive.enabled": False}))
    assert service.tick(now_mono=600 * MIN, now_dt=DAY) == []
    assert chat.calls == []


def test_first_nudge_only_after_idle_threshold() -> None:
    service, chat = _service()
    assert service.tick(now_mono=10 * MIN, now_dt=DAY) == []
    sent = service.tick(now_mono=46 * MIN, now_dt=DAY)
    assert len(sent) == 1
    assert chat.calls[0]["attempt"] == 1
    assert chat.calls[0]["before"] == 0


def test_followup_waits_interval_then_stops_at_limit() -> None:
    service, chat = _service()
    service.tick(now_mono=46 * MIN, now_dt=DAY)
    # 间隔没到，不发
    assert service.tick(now_mono=46 * MIN + 5 * MIN, now_dt=DAY) == []
    # 间隔到了 → 第 2 次（带上次条数）
    service.tick(now_mono=46 * MIN + 12 * MIN, now_dt=DAY)
    assert chat.calls[-1]["attempt"] == 2
    assert chat.calls[-1]["before"] == 1
    # 再来一次 → 第 3 条（1 + max_nudges=2）
    service.tick(now_mono=46 * MIN + 24 * MIN, now_dt=DAY)
    assert chat.calls[-1]["attempt"] == 3
    # 追问次数用完 → 安静等待
    assert service.tick(now_mono=46 * MIN + 60 * MIN, now_dt=DAY) == []


def test_user_reply_resets_chain() -> None:
    now = [0.0]
    service, chat = _service(clock=lambda: now[0])
    service.tick(now_mono=46 * MIN, now_dt=DAY)
    now[0] = 47 * MIN
    service.notify_user_message("c1")
    # 刚回完话 → 不算沉默
    assert service.tick(now_mono=47 * MIN, now_dt=DAY) == []
    assert service.pending_attempt("c1") == 0
    # 再过 idle 阈值才重新开口
    assert service.tick(now_mono=47 * MIN + 44 * MIN, now_dt=DAY) == []
    service.tick(now_mono=47 * MIN + 46 * MIN, now_dt=DAY)
    assert chat.calls[-1]["attempt"] == 1


def test_quiet_hours_block_and_wrap_midnight() -> None:
    assert in_quiet_hours(datetime(2026, 11, 29, 23, 30), "23:00-08:00")
    assert in_quiet_hours(datetime(2026, 11, 29, 2, 0), "23:00-08:00")
    assert not in_quiet_hours(datetime(2026, 11, 29, 12, 0), "23:00-08:00")

    service, chat = _service(settings=_Settings(**{"proactive.quiet_hours": "23:00-08:00"}))
    night = datetime(2026, 11, 29, 23, 30)
    assert service.tick(now_mono=120 * MIN, now_dt=night) == []
    assert chat.calls == []


def test_daily_cap_limits_total() -> None:
    service, chat = _service(
        settings=_Settings(
            **{
                "proactive.max_nudges": 5,
                "proactive.max_per_day": 2,
                "proactive.followup_minutes": 3,
            }
        )
    )
    service.tick(now_mono=46 * MIN, now_dt=DAY)
    service.tick(now_mono=50 * MIN, now_dt=DAY)
    assert len(chat.calls) == 2
    assert service.tick(now_mono=60 * MIN, now_dt=DAY) == []
    # 换一天重新计数
    service.tick(now_mono=90 * MIN, now_dt=datetime(2026, 11, 30, 12, 0))


def test_no_history_character_is_skipped() -> None:
    chat = _Chat(history_ids=())
    service, _ = _service(chat=chat)
    assert service.tick(now_mono=600 * MIN, now_dt=DAY) == []
    assert chat.calls == []


def test_generation_failure_backs_off() -> None:
    chat = _Chat(fail=True)
    service, _ = _service(chat=chat)
    assert service.tick(now_mono=46 * MIN, now_dt=DAY) == []
    # 失败后 5 分钟内不重试
    service.tick(now_mono=48 * MIN, now_dt=DAY)
    assert len(chat.calls) == 1
    # 退避结束后再试
    service.tick(now_mono=52 * MIN, now_dt=DAY)
    assert len(chat.calls) == 2


def test_on_message_callback_receives_message() -> None:
    received: list[tuple[str, object]] = []
    service, _ = _service(on_message=lambda cid, msg: received.append((cid, msg)))
    service.tick(now_mono=46 * MIN, now_dt=DAY)
    assert received and received[0][0] == "c1"
    assert received[0][1].content == "我来找你啦"
