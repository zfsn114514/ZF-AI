"""SQLite 连接管理：每线程独立连接。

为什么选「每线程独立连接」而不是 ``check_same_thread=False`` + 全局锁
-------------------------------------------------------------------
1. SQLite 的同一连接本就不支持跨线程并发使用；共享一条连接 +
   全局大锁会把所有读写完全串行化，UI/Provider 回调线程稍有慢查询
   就互相阻塞，难以满足「回调不阻塞超过 50ms」的铁律。
2. 每线程独立连接配合 WAL 模式：读读并行、读写并行，只有写-写需要
   排队；写冲突由 ``busy_timeout`` 让 SQLite 在锁上短暂等待解决，
   不会出现 "database is locked" 异常，也不会死锁（单写者队列）。
3. 连接生命周期与线程绑定（``threading.local``），随线程结束自动
   回收，无需手动归还连接，杜绝跨线程复用连接导致的崩溃。

事务模型
--------
连接以 ``isolation_level=None``（autocommit）打开，事务完全由本模块
显式控制：``write()`` 在最外层执行 ``BEGIN IMMEDIATE``（写入意图，
尽早拿写锁、避免升级死锁）并在成功时 COMMIT、异常时 ROLLBACK。
若调用点已处于本线程的事务中（例如 ``Database.transaction()`` 包裹
多个 Repository 操作），内层 ``write()`` 会直接加入当前事务，由
最外层统一提交或回滚，从而保证跨表操作的原子性。
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from collections.abc import Iterator
from pathlib import Path

__all__ = ["ConnectionManager"]


class ConnectionManager:
    """按线程维护独立连接，并提供显式事务边界。"""

    def __init__(self, db_path: str | Path, *, busy_timeout_ms: int = 10_000) -> None:
        self._path = Path(db_path)
        # 数据库文件所在目录不存在时自动创建（例如首次运行的用户数据目录）
        if str(self._path.parent):
            self._path.parent.mkdir(parents=True, exist_ok=True)
        self._busy_timeout_ms = int(busy_timeout_ms)
        self._local = threading.local()

    # ------------------------------------------------------------------
    # 连接
    # ------------------------------------------------------------------

    def _new_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            str(self._path),
            timeout=self._busy_timeout_ms / 1000.0,
            isolation_level=None,  # autocommit；事务由 write() 显式控制
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute(f"PRAGMA busy_timeout={int(self._busy_timeout_ms)}")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    @property
    def connection(self) -> sqlite3.Connection:
        """返回当前线程的连接（惰性创建）。"""
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = self._new_connection()
            self._local.conn = conn
            self._local.tx_depth = 0
        elif getattr(self._local, "tx_depth", 0) == 0:
            pass  # 连接复用；autocommit 模式下无遗留事务
        return conn

    # ------------------------------------------------------------------
    # 事务边界
    # ------------------------------------------------------------------

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        """只读访问：autocommit 模式下天然无脏写；若已在事务中则加入之。"""
        yield self.connection

    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        """写入访问：最外层开启 IMMEDIATE 事务并提交/回滚；内层加入当前事务。"""
        conn = self.connection
        if getattr(self._local, "tx_depth", 0) > 0:
            # 已在事务中：加入之，提交/回滚交给最外层（保证多表操作原子）
            yield conn
            return
        conn.execute("BEGIN IMMEDIATE")
        self._local.tx_depth = 1
        try:
            yield conn
        except BaseException:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:  # pragma: no cover - 连接已损坏时尽力而为
                pass
            raise
        else:
            conn.execute("COMMIT")
        finally:
            self._local.tx_depth = 0

    # 语义别名：Database.transaction() 对外暴露
    transaction = write

    def in_transaction(self) -> bool:
        """当前线程是否处于显式事务中。"""
        return getattr(self._local, "tx_depth", 0) > 0

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------

    def close(self) -> None:
        """关闭当前线程的连接（其他线程的连接随线程结束自动回收）。"""
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            try:
                conn.close()
            finally:
                self._local.conn = None
                self._local.tx_depth = 0
