"""集成测试公共配置：离屏渲染 + 事件循环清理。"""
from __future__ import annotations

import os

# 必须在 PySide6 被导入之前设置离屏平台
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
