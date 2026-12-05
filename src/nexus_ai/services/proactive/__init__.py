"""主动消息：角色在用户长时间沉默时自己开口（可开关）。"""
from .service import ProactiveService, in_quiet_hours, parse_quiet_hours

__all__ = ["ProactiveService", "in_quiet_hours", "parse_quiet_hours"]
