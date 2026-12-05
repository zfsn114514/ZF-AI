"""PyInstaller 打包入口（Agent 10 所有，业务无关）。

**直接复用源码入口 ``main.py`` 的 ``main()``**——打包产物与
``python main.py`` 的行为必须**完全一致**：同样的日志落盘、异常兜底、
qasync 事件循环、信号处理与退出码。

早先这里另写了一份"精简版"入口：既没配日志（崩溃时**什么都不输出**，
只剩一个退出码 1），也没走 qasync——打包产物因此与源码运行表现不一致。
现在只有一条启动路径。

注意
----
``SPECPATH`` 是 **PyInstaller 打包期**的变量，**运行期不存在**——
在冻结后的 exe 里引用它会直接 NameError，进程秒退且没有任何日志。
运行期一律用 ``sys.frozen`` 判断，源码运行时才需要补 ``sys.path``。
"""
from __future__ import annotations

import sys
from pathlib import Path

# 源码运行时（python packaging/entry_point.py）需要把仓库根与 src 放进路径；
# 打包运行时 PyInstaller 已把 main/bootstrap 收进 PYZ，直接 import 即可。
if not getattr(sys, "frozen", False):
    _ROOT = Path(__file__).resolve().parent.parent
    for _path in (str(_ROOT), str(_ROOT / "src")):
        if _path not in sys.path and Path(_path).is_dir():
            sys.path.insert(0, _path)

from main import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
