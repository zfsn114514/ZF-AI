"""语音服务测试包。

存在 ``__init__.py`` 是为了给测试模块唯一全名（``tests.voice.*``）：
否则 ``tests/voice/test_service.py`` 会与 ``tests/services/settings/test_service.py``
在 pytest 收集阶段撞名，导致整轮收集失败。
"""
