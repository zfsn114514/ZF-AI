"""情感估计与心情映射。

优先使用关系服务（Agent 03）提供的 ``estimate_sentiment``；不可用时退回
本模块的确定性启发式实现（零依赖、毫秒级、可复现）。
"""
from __future__ import annotations

__all__ = ["estimate_sentiment", "mood_from_sentiment", "POSITIVE_WORDS", "NEGATIVE_WORDS"]

#: 正向词（命中即加分）
POSITIVE_WORDS: tuple[str, ...] = (
    "开心", "高兴", "喜欢", "爱", "棒", "好", "谢谢", "感谢", "厉害", "优秀",
    "舒服", "温暖", "期待", "兴奋", "满足", "幸福", "笑", "有趣", "漂亮",
    "喜欢", "感动", "安心", "放心", "加油", "支持", "同意", "太好了",
)

#: 负向词（命中即减分）
NEGATIVE_WORDS: tuple[str, ...] = (
    "难过", "伤心", "累", "痛苦", "生气", "讨厌", "烦", "焦虑", "担心", "害怕",
    "孤独", "寂寞", "失望", "委屈", "后悔", "崩溃", "压力", "糟糕", "糟",
    "不想", "讨厌", "生气", "吵", "分手", "失败", "抱歉",
)

#: 程度副词：放大情感权重
_INTENSIFIERS = ("很", "非常", "特别", "超", "极其", "太", "十分", "好", "真的")


def estimate_sentiment(text: str) -> float:
    """返回 ``[-1.0, 1.0]`` 的情感分值（确定性启发式）。"""
    if not text:
        return 0.0
    lowered = str(text).lower()
    score = 0.0
    for word in POSITIVE_WORDS:
        if word in lowered:
            score += 0.2
    for word in NEGATIVE_WORDS:
        if word in lowered:
            score -= 0.2
    if score == 0.0:
        return 0.0
    # 程度副词加权
    for word in _INTENSIFIERS:
        if word in lowered:
            score *= 1.4
            break
    return max(-1.0, min(1.0, round(score, 3)))


def mood_from_sentiment(sentiment: float | None) -> str:
    """情感分 → 心情标签。

    * ``> 0.3``  → 愉快
    * ``< -0.3`` → 低落
    * 其余      → 平静
    """
    try:
        value = float(sentiment or 0.0)
    except (TypeError, ValueError):
        value = 0.0
    if value > 0.3:
        return "愉快"
    if value < -0.3:
        return "低落"
    return "平静"
