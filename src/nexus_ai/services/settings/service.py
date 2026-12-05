"""SettingsServiceImpl：内存缓存 + 异步落盘的键值设置服务。

实现 `nexus_ai.ui.viewmodels.interfaces.SettingsService` 协议
（get / set），并额外提供可选能力（不破坏 runtime_checkable 协议）：

- ``add_changed_callback`` / ``remove_changed_callback``：变更订阅，
  回调签名 ``callback(key, old_value, new_value)``。
- ``flush()`` / ``close()``：手动落盘与关闭（atexit 自动兜底）。
- ``all_settings()``：读取全部当前值（含默认值补全）。

存储后端通过 ``KVBackend`` 抽象：JSON 文件后端为默认实现，
工厂函数探测到 Agent 02 的 ``settings_kv`` 仓库时会注入仓库后端。
"""
from __future__ import annotations

import atexit
import json
import logging
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Protocol

from .schema import SCHEMA, validate

_logger = logging.getLogger(__name__)

#: 落盘防抖间隔（秒）：set 只写内存，后台线程合并写入，保证 set 延迟 <5ms
FLUSH_DEBOUNCE_SECONDS = 0.2


class KVBackend(Protocol):
    """存储后端协议：load_all 返回键值表，save_all 原子覆盖。"""

    def load_all(self) -> dict[str, Any]: ...

    def save_all(self, data: dict[str, Any]) -> None: ...

    @property
    def backend_name(self) -> str: ...


class JsonFileBackend:
    """JSON 文件后端：原子写（临时文件 + os.replace）+ 跨进程文件锁。

    - 文件不存在：视为空（全部走默认值）。
    - JSON 损坏：备份为 ``settings.json.corrupt`` 后按空处理（自动恢复默认）。
    """

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._io_lock = threading.Lock()
        self._lock_path = self._path.with_suffix(self._path.suffix + ".lock")

    @property
    def backend_name(self) -> str:
        return "json"

    @property
    def path(self) -> Path:
        return self._path

    def load_all(self) -> dict[str, Any]:
        with self._process_lock():
            return self._load_unlocked()

    def _load_unlocked(self) -> dict[str, Any]:
        if not self._path.exists():
            return {}
        try:
            raw = self._path.read_text(encoding="utf-8")
            if not raw.strip():
                return {}
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("顶层结构必须是对象")
            return data
        except (OSError, ValueError) as exc:
            backup = self._path.with_suffix(self._path.suffix + ".corrupt")
            try:
                os.replace(self._path, backup)
                _logger.warning(
                    "settings.json 损坏（%s），已备份到 %s 并恢复默认设置", exc, backup,
                )
            except OSError:
                _logger.warning("settings.json 损坏（%s），且备份失败，按默认处理", exc)
            return {}

    def save_all(self, data: dict[str, Any]) -> None:
        payload = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True)
        with self._process_lock():
            self._path.parent.mkdir(parents=True, exist_ok=True)
            # 临时文件 + os.replace：同目录保证同一文件系统，replace 原子生效
            fd, tmp_name = tempfile.mkstemp(
                dir=str(self._path.parent), prefix=".settings-", suffix=".tmp",
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fp:
                    fp.write(payload)
                    fp.flush()
                    os.fsync(fp.fileno())
                os.replace(tmp_name, self._path)
            except BaseException:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise

    def _process_lock(self):
        """跨进程文件锁：Windows 用 msvcrt.locking，POSIX 用 fcntl.flock。"""
        return _ProcessFileLock(self._lock_path)


class _ProcessFileLock:
    """轻量跨进程锁，锁失败降级为无锁（记录日志，不阻断主流程）。"""

    def __init__(self, lock_path: Path) -> None:
        self._lock_path = lock_path
        self._fd: int | None = None

    def __enter__(self) -> "_ProcessFileLock":
        try:
            self._lock_path.parent.mkdir(parents=True, exist_ok=True)
            self._fd = os.open(str(self._lock_path), os.O_CREAT | os.O_RDWR)
            try:
                import msvcrt

                deadline = time.monotonic() + 5.0
                while True:
                    try:
                        msvcrt.locking(self._fd, msvcrt.LK_NBLCK, 1)
                        break
                    except OSError:
                        if time.monotonic() >= deadline:
                            _logger.warning("settings 文件锁等待超时，降级继续")
                            break
                        time.sleep(0.01)
            except ImportError:
                import fcntl

                fcntl.flock(self._fd, fcntl.LOCK_EX)
        except OSError as exc:
            _logger.debug("文件锁不可用（%s），降级为进程内锁", exc)
            self._release_fd()
        return self

    def __exit__(self, *exc_info) -> None:
        if self._fd is not None:
            try:
                import msvcrt

                msvcrt.locking(self._fd, msvcrt.LK_UNLCK, 1)
            except ImportError:
                import fcntl

                fcntl.flock(self._fd, fcntl.LOCK_UN)
            except OSError:
                pass
            self._release_fd()

    def _release_fd(self) -> None:
        if self._fd is not None:
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None


class RepositoryBackend:
    """Agent 02 ``settings_kv`` 仓库适配器（工厂探测成功时启用）。

    兼容两种仓库形态：
    - 提供 ``get_all()`` / ``load_all()`` 的全量接口；
    - 只有 ``get(key, default)`` / ``set(key, value)`` 的增量接口
      （Agent 02 的 ``SQLiteSettingsRepository`` 即此种）——此时按
      ``SCHEMA`` 中的已知键逐个探测，未注册键无法枚举（记 DEBUG 日志）。

    ``path`` 属性暴露底层存储位置（JSON 文件或 SQLite 库），
    便于 UI/诊断展示与验收脚本检查。
    """

    def __init__(self, repository: Any, *, path: Any = None, schema: dict | None = None) -> None:
        self._repo = repository
        self._path = Path(path) if path is not None else None
        self._schema = schema if schema is not None else SCHEMA

    @property
    def backend_name(self) -> str:
        return "repository"

    @property
    def path(self) -> Path | None:
        """底层存储路径（SQLite 库文件）。"""
        return self._path

    def load_all(self) -> dict[str, Any]:
        if hasattr(self._repo, "get_all"):
            return dict(self._repo.get_all() or {})
        if hasattr(self._repo, "load_all"):
            return dict(self._repo.load_all() or {})
        # 仅有 get/set 的增量仓库：按已知键探测
        result: dict[str, Any] = {}
        sentinel = object()
        for key in self._schema:
            value = self._repo.get(key, sentinel)
            if value is not sentinel:
                result[key] = value
        return result

    def save_all(self, data: dict[str, Any]) -> None:
        current = self.load_all()
        for key, value in data.items():
            if current.get(key) != value:
                self._repo.set(key, value)


class SettingsServiceImpl:
    """设置服务实现：内存缓存 + 防抖异步落盘 + 文件锁原子写。"""

    def __init__(
        self,
        backend: KVBackend,
        *,
        schema: dict = SCHEMA,
        auto_start_flusher: bool = True,
    ) -> None:
        self._backend = backend
        self._schema = schema
        self._lock = threading.RLock()
        self._cache: dict[str, Any] = backend.load_all()
        self._dirty = False
        self._closed = False
        self._callbacks: list[Callable[[str, Any, Any], None]] = []
        self._flush_event = threading.Event()
        self._flusher: threading.Thread | None = None
        if auto_start_flusher:
            self._flusher = threading.Thread(
                target=self._flush_loop, name="settings-flusher", daemon=True,
            )
            self._flusher.start()
        atexit.register(self.close)

    # ------------------------------------------------------------------
    # 协议方法：get / set
    # ------------------------------------------------------------------
    def get(self, key: str, default: Any = None) -> Any:
        """读取设置。已知键类型不合法时自动回默认值并打日志。"""
        meta = self._schema.get(key)
        with self._lock:
            stored = self._cache.get(key)
        if stored is None:
            # 未存储：调用方显式给了 default 则尊重调用方，否则已知键回 Schema 默认
            if default is not None:
                return default
            meta = self._schema.get(key)
            return meta.default if meta is not None else None
        if meta is not None and not self._type_ok(stored, meta.type):
            _logger.warning(
                "设置 %s 的存储值类型不合法（%s），回退默认值 %r",
                key, type(stored).__name__, meta.default,
            )
            return meta.default
        return stored

    def set(self, key: str, value: Any) -> None:
        """写入设置。

        V0.2 语义：**永不抛异常给 UI**——不适配的值按 schema.validate 的
        结果"钳制 / 回退默认值"处理，并把修正原因写入 WARNING 日志。

        - 数值越界：钳制到区间；
        - bool 传入 0/1/"true" 等：归一化；
        - 字符串格式非法（如 quiet_hours）：回默认值；
        - 类型完全不匹配：回默认值；
        - ``set(key, None)``：恢复默认值；
        - 未知键：允许写入 + WARNING。
        """
        result = validate(key, value)
        if result.unknown:
            _logger.warning("写入未注册的设置键 %s=%r（允许，但缺少校验）", key, value)
            new_value = value
        elif value is None:
            new_value = self._schema[key].default if key in self._schema else None
        else:
            new_value = result.value
            if result.reason:
                _logger.warning("设置项 %s 写入值 %r 已被修正：%s", key, value, result.reason)

        with self._lock:
            # old 取"生效值"语义：未存储过的已知键以 Schema 默认值为旧值
            if key in self._cache:
                old = self._cache[key]
            elif key in self._schema:
                old = self._schema[key].default
            else:
                old = None
            self._cache[key] = new_value
            self._dirty = True
        self._flush_event.set()
        self._notify(key, old, new_value)

    # ------------------------------------------------------------------
    # 可选扩展能力（超出协议部分，均为显式方法，不破坏 runtime_checkable）
    # ------------------------------------------------------------------
    def add_changed_callback(
        self, callback: Callable[[str, Any, Any], None],
    ) -> None:
        """订阅变更：callback(key, old_value, new_value)，在 set 调用线程同步执行。"""
        with self._lock:
            if callback not in self._callbacks:
                self._callbacks.append(callback)

    def remove_changed_callback(
        self, callback: Callable[[str, Any, Any], None],
    ) -> None:
        with self._lock:
            if callback in self._callbacks:
                self._callbacks.remove(callback)

    @property
    def changed_callbacks(self) -> tuple:
        """当前已注册的变更回调（只读视图）。"""
        with self._lock:
            return tuple(self._callbacks)

    def all_settings(self) -> dict[str, Any]:
        """全部当前值，默认值补全（不返回 None 占位）。"""
        with self._lock:
            stored = dict(self._cache)
        result = {key: f.default for key, f in self._schema.items()}
        result.update(
            {k: v for k, v in stored.items()
             if k not in self._schema or self._type_ok(v, self._schema[k].type)},
        )
        return result

    @property
    def backend_name(self) -> str:
        return self._backend.backend_name

    def flush(self) -> None:
        """同步落盘（测试与退出前使用）。"""
        with self._lock:
            dirty = self._dirty
            snapshot = dict(self._cache)
            self._dirty = False
        if dirty:
            self._backend.save_all(snapshot)

    def close(self) -> None:
        """停止后台线程并落盘剩余脏数据。"""
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self._flush_event.set()
        if self._flusher is not None and self._flusher is not threading.current_thread():
            self._flusher.join(timeout=2.0)
        try:
            self.flush()
        except Exception:  # noqa: BLE001 - 退出兜底不能抛
            _logger.exception("设置服务关闭时落盘失败")

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    def _flush_loop(self) -> None:
        while True:
            self._flush_event.wait()
            with self._lock:
                if self._closed:
                    return
            self._flush_event.clear()
            time.sleep(FLUSH_DEBOUNCE_SECONDS)  # 防抖：合并窗口内的多次写入
            try:
                self.flush()
            except Exception:  # noqa: BLE001
                _logger.exception("设置落盘失败，将在下次变更时重试")
                with self._lock:
                    self._dirty = True

    def _notify(self, key: str, old: Any, new: Any) -> None:
        with self._lock:
            callbacks = tuple(self._callbacks)
        for cb in callbacks:
            try:
                cb(key, old, new)
            except Exception:  # noqa: BLE001
                _logger.exception("设置变更回调执行失败（key=%s）", key)

    @staticmethod
    def _type_ok(value: Any, expected) -> bool:
        if isinstance(value, bool):
            types = expected if isinstance(expected, tuple) else (expected,)
            return bool in types
        return isinstance(value, expected)


def default_settings_path() -> Path:
    """设置文件路径：与数据库、日志统一由 core.config 决定。

    V0.2 修复：不再自行拼接 ``%APPDATA%``——否则 ``NEXUS_AI_HOME`` /
    ``--data-dir`` 只对部分模块生效，测试之间会互相污染。

    兼容读取老环境变量 ``NEXUS_AI_DATA_DIR``（V0.1 之前的用户可能设过）：
    仅在未设置 ``NEXUS_AI_HOME`` 时生效——``NEXUS_AI_HOME`` 是 core.config
    规定的唯一路径注入手段，优先级更高。
    """
    legacy = os.environ.get("NEXUS_AI_DATA_DIR")
    if legacy and not os.environ.get("NEXUS_AI_HOME"):
        return Path(legacy).expanduser() / "settings.json"

    try:
        from nexus_ai.core.config import get_app_paths

        paths = get_app_paths()
        settings_path = getattr(paths, "settings_path", None)
        if settings_path is not None:
            return Path(settings_path)
        return Path(paths.data_dir) / "settings.json"
    except Exception:  # noqa: BLE001 - core 未就绪时的兜底
        if os.name == "nt":
            base = Path(
                os.environ.get("APPDATA", str(Path.home() / "AppData/Roaming")),
            ) / "NexusAI"
        else:
            base = Path(
                os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config")),
            ) / "NexusAI"
        return base / "settings.json"
