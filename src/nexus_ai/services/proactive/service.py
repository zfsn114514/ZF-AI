"""角色"活着"的主动消息编排（沉默 → 主动开口 → 没回 → 想想再问）。

与 UI 解耦：本模块只依赖 ChatService / CharacterService / Settings 三个能力，
定时线程里调用 ``chat.generate_unsolicited``，把结果通过 ``on_message`` 回调
交出去（回调可能来自后台线程，UI 需自行 marshal 回主线程）。
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Callable

_logger = logging.getLogger(__name__)

__all__ = ["ProactiveService", "parse_quiet_hours", "in_quiet_hours"]


def parse_quiet_hours(text: str) -> tuple[datetime.time, datetime.time] | None:
    """解析 ``HH:MM-HH:MM``；格式非法返回 None（视为无免打扰）。"""
    try:
        start_s, end_s = (text or "").split("-", 1)
        start = datetime.strptime(start_s.strip(), "%H:%M").time()
        end = datetime.strptime(end_s.strip(), "%H:%M").time()
    except (ValueError, AttributeError):
        return None
    return start, end


def in_quiet_hours(now: datetime, window: str) -> bool:
    """``now`` 是否落在免打扰时段（支持跨零点，如 23:00-08:00）。"""
    parsed = parse_quiet_hours(window)
    if parsed is None:
        return False
    start, end = parsed
    current = now.time()
    if start <= end:
        return start <= current < end
    return current >= start or current < end


class ProactiveService:
    """周期性检查"谁被我晾太久了"，让角色主动开口。

    规则（每次 tick 对每个角色独立判断）：

    * 开关 ``proactive.enabled`` 关闭 → 什么都不做；
    * 免打扰时段内 → 不发；
    * 用户沉默 >= ``proactive.idle_minutes`` → 主动发第 1 条；
    * 已经发过、用户仍没回：每 ``proactive.followup_minutes`` 追问 1 条，
      最多 ``proactive.max_nudges`` 条（0 表示只发不追问）；
    * 用户一旦回话，整条"追问链"重置；
    * 每个角色每天最多 ``proactive.max_per_day`` 条。
    """

    def __init__(
        self,
        chat_service: Any,
        character_service: Any,
        settings: Any,
        *,
        on_message: Callable[[str, Any], None] | None = None,
        interval: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = datetime.now,
    ) -> None:
        self._chat = chat_service
        self._characters = character_service
        self._settings = settings
        self.on_message = on_message
        self._interval = max(5.0, float(interval))
        self._clock = clock
        self._now = now

        self._lock = threading.RLock()
        self._started_at = clock()
        self._nudges: dict[str, list[tuple[float, int]]] = {}
        self._user_replied_at: dict[str, float] = {}
        self._daily: dict[str, tuple[str, int]] = {}
        self._cooldown: dict[str, float] = {}
        self._last_attempt: dict[str, int] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._cancel = threading.Event()

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, daemon=True, name="nexus-proactive"
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._cancel.set()
        thread = self._thread
        self._thread = None
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)

    def _loop(self) -> None:
        # 启动后先等一会儿再检查，避免刚打开软件就把历史里的沉默当成"现在"
        if self._stop.wait(self._interval):
            return
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - 定时任务绝不能把进程搞崩
                _logger.exception("主动消息巡检失败")
            if self._stop.wait(self._interval):
                break

    # ------------------------------------------------------------------
    # 外部通知
    # ------------------------------------------------------------------
    def notify_user_message(self, character_id: str) -> None:
        """用户发话了：重置该角色的追问链与冷却。"""
        with self._lock:
            self._nudges.pop(character_id, None)
            self._last_attempt.pop(character_id, None)
            self._cooldown.pop(character_id, None)
            self._user_replied_at[character_id] = self._clock()

    def reset(self, character_id: str | None = None) -> None:
        with self._lock:
            if character_id is None:
                self._nudges.clear()
                self._daily.clear()
                self._cooldown.clear()
                self._last_attempt.clear()
                self._user_replied_at.clear()
            else:
                self.notify_user_message(character_id)

    def pending_attempt(self, character_id: str) -> int:
        with self._lock:
            return len(self._nudges.get(character_id, ()))

    # ------------------------------------------------------------------
    # 判定
    # ------------------------------------------------------------------
    def _setting(self, key: str, default):
        try:
            value = self._settings.get(key, default) if self._settings is not None else default
        except Exception:  # noqa: BLE001
            return default
        return default if value is None else value

    def _quiet(self, now_dt: datetime) -> bool:
        return in_quiet_hours(now_dt, str(self._setting("proactive.quiet_hours", "")))

    def _last_user_at(self, character_id: str) -> float:
        stamps = [self._started_at]
        lookup = getattr(self._chat, "last_user_activity", None)
        if callable(lookup):
            try:
                value = lookup(character_id)
            except Exception:  # noqa: BLE001
                value = None
            if value is not None:
                stamps.append(float(value))
        with self._lock:
            replied = self._user_replied_at.get(character_id)
        if replied is not None:
            stamps.append(replied)
        return max(stamps)

    def _has_history(self, character_id: str) -> bool:
        try:
            return bool(self._chat.get_history(character_id))
        except Exception:  # noqa: BLE001
            return False

    def _daily_allowed(self, character_id: str, now_dt: datetime, cap: int) -> bool:
        day = now_dt.strftime("%Y-%m-%d")
        with self._lock:
            stored_day, count = self._daily.get(character_id, (day, 0))
        if stored_day != day:
            count = 0
            with self._lock:
                self._daily[character_id] = (day, 0)
        return count < cap

    def _bump_daily(self, character_id: str, now_dt: datetime) -> None:
        day = now_dt.strftime("%Y-%m-%d")
        with self._lock:
            stored_day, count = self._daily.get(character_id, (day, 0))
            self._daily[character_id] = (day, count + 1 if stored_day == day else 1)

    def tick(
        self, *, now_mono: float | None = None, now_dt: datetime | None = None
    ) -> list[Any]:
        """检查一轮并返回本次真正发出的消息列表（测试直接调用它）。"""
        if not bool(self._setting("proactive.enabled", False)):
            return []
        now_mono = self._clock() if now_mono is None else float(now_mono)
        now_dt = self._now() if now_dt is None else now_dt
        if self._quiet(now_dt):
            return []

        idle_minutes = max(5, int(self._setting("proactive.idle_minutes", 45)))
        follow_minutes = max(3, int(self._setting("proactive.followup_minutes", 12)))
        max_nudges = max(0, min(5, int(self._setting("proactive.max_nudges", 2))))
        daily_cap = max(0, int(self._setting("proactive.max_per_day", 3)))
        if daily_cap <= 0:
            return []

        try:
            characters = list(self._characters.list_characters())
        except Exception:  # noqa: BLE001
            _logger.exception("主动消息读取角色列表失败")
            return []

        sent: list[Any] = []
        for character in characters:
            cid = getattr(character, "id", "")
            if not cid or not self._has_history(cid):
                continue

            with self._lock:
                nudges = list(self._nudges.get(cid, ()))
                cooldown_until = self._cooldown.get(cid, 0.0)
            if now_mono < cooldown_until:
                continue
            last_user = self._last_user_at(cid)
            # 用户回话了 → 整条追问链作废
            if nudges and last_user > nudges[-1][0]:
                with self._lock:
                    self._nudges.pop(cid, None)
                nudges = []

            if not nudges:
                silence = now_mono - max(last_user, self._started_at)
                if silence < idle_minutes * 60:
                    continue
                attempt, sent_before = 1, 0
            else:
                if len(nudges) >= 1 + max_nudges:
                    continue  # 追问次数用完，安静等用户
                since_last = now_mono - nudges[-1][0]
                if since_last < follow_minutes * 60:
                    continue
                attempt, sent_before = nudges[-1][1] + 1, len(nudges)

            if not self._daily_allowed(cid, now_dt, daily_cap):
                continue

            try:
                message = self._chat.generate_unsolicited(
                    cid,
                    attempt=attempt,
                    silence_minutes=int(max(0.0, now_mono - last_user) // 60),
                    sent_before=sent_before,
                    cancel_check=self._cancel,
                )
            except Exception:  # noqa: BLE001
                _logger.exception("主动消息生成异常（角色 %s）", cid)
                message = None
            if message is None:
                # 失败（通常是没配模型）→ 退避 5 分钟，别每 30 秒重试
                with self._lock:
                    self._cooldown[cid] = now_mono + 300
                continue

            with self._lock:
                self._nudges.setdefault(cid, []).append((now_mono, attempt))
            self._bump_daily(cid, now_dt)
            sent.append(message)
            if self.on_message is not None:
                try:
                    self.on_message(cid, message)
                except Exception:  # noqa: BLE001
                    _logger.exception("主动消息回调失败（角色 %s）", cid)
        return sent
