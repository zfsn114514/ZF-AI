"""轻量情感估计（零依赖、零模型调用、确定性）。

为什么不用 LLM
--------------
关系演化需要在**任何时候都可用**：用户还没配 Provider、用的是本地小模型、
或用户主动关闭了自动功能时，关系依然应该能变化。调用模型做情感判断会让
"关系会随相处改变"这个核心体验变成可有可无的附加项，还引入延迟与成本。

因此这里用**确定性词表打分**：同样的文本永远得到同样的分数，行为可预测、
可测试、无网络依赖。LLM 情感分析可以作为增强路径叠加（取加权平均），
但基线必须自己站得住。

打分规则
--------
1. 命中正面词 +1，负面词 -1；强度词（"特别""非常"）加权；
2. 否定前缀（"不""没""别""无"）把紧随其后的情感词翻转符号
   （"不喜欢" → 负面，"不太好" → 弱负面）；
3. 分数按命中次数归一化后裁剪到 [-1, 1]——命中越多，单个词的权重越小，
   避免长文本里的偶然用词把整体情绪带偏；
4. 未命中任何情感词时返回 0.0（中性）。
"""
from __future__ import annotations

import re

__all__ = ["estimate_sentiment", "POSITIVE_WORDS", "NEGATIVE_WORDS", "INTENSIFIERS"]

#: 正面词
POSITIVE_WORDS: tuple[str, ...] = (
    "喜欢", "喜爱", "爱", "开心", "高兴", "愉快", "快乐", "开心极了", "太棒",
    "棒", "好厉害", "厉害", "优秀", "感谢", "谢谢", "多谢", "抱歉道歉", "对不起",
    "满意", "满足", "舒服", "安心", "温暖", "幸福", "期待", "兴奋", "激动",
    "哈哈", "嘿嘿", "笑", "微笑", "可爱", "漂亮", "美好", "喜欢极了", "有趣",
    "有意思", "欣赏", "信任", "放心", "支持", "帮你", "帮助", "陪伴", "想你",
    "想你啦", "关心", "在乎", "顺利", "成功", "搞定", "太好了", "真棒",
    "happy", "love", "great", "thanks", "thank", "awesome", "wonderful",
    "nice", "good", "glad", "excited", "beautiful", "kind", "helpful",
)

#: 负面词
NEGATIVE_WORDS: tuple[str, ...] = (
    "讨厌", "厌恶", "生气", "愤怒", "火大", "恼火", "难过", "伤心", "悲伤",
    "失望", "沮丧", "郁闷", "烦躁", "烦", "累", "疲惫", "痛苦", "难受", "糟糕",
    "可怕", "恐怖", "崩溃", "孤独", "寂寞", "害怕", "恐惧", "担心", "焦虑",
    "不安", "紧张", "压力", "后悔", "遗憾", "错误", "失败", "搞砸", "笨",
    "讨厌死了", "滚", "闭嘴", "烦死", "恶心", "受不了", "不想", "别",
    "sad", "hate", "angry", "terrible", "awful", "bad", "tired", "sorry",
    "upset", "worried", "afraid", "lonely", "depressed", "fail",
)

#: 强度修饰词（命中则权重加倍）
INTENSIFIERS: tuple[str, ...] = (
    "非常", "特别", "极其", "极为", "十分", "超级", "真的", "好", "太", "很",
    "极其喜欢", "特别开心",
)

#: 否定前缀（出现在情感词前若干字符内则翻转符号）
_NEGATIONS: tuple[str, ...] = ("不", "没", "没有", "别", "无", "未", "并不", "不太")

#: 否定前缀的最大回看距离（字符）
_NEGATION_WINDOW = 3

_NEGATION_RE = re.compile("|".join(re.escape(word) for word in _NEGATIONS))
_INTENSIFIER_RE = re.compile("|".join(re.escape(word) for word in INTENSIFIERS))


def _is_negated(text: str, start: int) -> bool:
    """判断该位置的情感词是否被否定前缀修饰。"""
    prefix = text[max(0, start - _NEGATION_WINDOW) : start]
    return bool(_NEGATION_RE.search(prefix))


def _intensity(text: str, start: int) -> float:
    """强度修饰：情感词前 2 字符内有强度词则加权。"""
    prefix = text[max(0, start - 2) : start]
    return 1.5 if _INTENSIFIER_RE.search(prefix) else 1.0


def estimate_sentiment(text: str) -> float:
    """估计文本的情感倾向，返回 ``[-1.0, 1.0]``。

    :param text: 待分析的文本（用户发言、角色回复等）。
    :return: 正值偏正面，负值偏负面，0.0 表示中性或未命中情感词。

    该函数是**纯函数**：相同输入永远返回相同输出，不依赖时间、随机数或网络。
    """
    if not text or not text.strip():
        return 0.0

    lowered = text.lower()
    score = 0.0
    hits = 0

    for word in POSITIVE_WORDS:
        start = lowered.find(word)
        while start != -1:
            weight = _intensity(lowered, start)
            score += -weight if _is_negated(lowered, start) else weight
            hits += 1
            start = lowered.find(word, start + 1)

    for word in NEGATIVE_WORDS:
        start = lowered.find(word)
        while start != -1:
            weight = _intensity(lowered, start)
            score += weight if _is_negated(lowered, start) else -weight
            hits += 1
            start = lowered.find(word, start + 1)

    if hits == 0:
        return 0.0

    # 归一化：命中越多，单个词的权重越小（长文本不被偶然用词带偏）
    normalized = score / (hits ** 0.5)
    return round(max(-1.0, min(1.0, normalized)), 4)
