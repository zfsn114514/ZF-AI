"""从历史对话中启发式提炼候选记忆（零依赖、零模型调用）。

为什么不用 LLM
--------------
记忆提取的"理想方案"是让模型读对话输出结构化记忆，但在以下场景会
完全失效，而这些场景恰恰是用户第一次打开软件时的全部场景：

* 用户还没配置任何 Provider（全新安装）；
* 配置的是本地小模型，指令遵循能力不足，输出无法稳定解析；
* 用户关闭了「自动提取」，希望手动控制记忆内容。

因此本模块提供**确定性规则提取**作为基线能力：它永远可用、永远在
毫秒级返回、结果可被用户完整预测。LLM 提取作为增强路径，在
``MemoryServiceImpl`` 中留出了接入点（``extractor`` 参数），后续可由
设置项切换，两者共用同一套去重与入库流程。

提取规则
--------
1. **切句**：按中英文句末标点与换行切分，保留原句（不重写用户措辞——
   记忆是用户的事实，不是模型的转述）。
2. **过滤**：过短、纯疑问、纯语气词、纯表情、指令性寒暄一律丢弃。
3. **分类**：按命中词表判定 fact / preference / event / relationship。
4. **打分**：自我陈述句式给高基线，情感强度修饰词、具体信息量加分。
5. **去重**：与已有记忆、以及候选之间做字符二元组 Jaccard 相似度比较，
   超过阈值视为重复（同义改写不重复入库）。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

__all__ = [
    "Candidate",
    "extract_candidates",
    "normalize_for_dedup",
    "similarity",
    "DEFAULT_DEDUP_THRESHOLD",
]

#: 与已有记忆的 Jaccard 相似度超过该值即视为重复
DEFAULT_DEDUP_THRESHOLD = 0.62

#: 候选记忆的最短/最长字符数（过短无信息，过长多半是叙事而非事实）
MIN_LEN = 6
MAX_LEN = 60

# 句子切分：中英文句末标点 + 换行。不用 re.split 的 lookbehind 是为了
# 兼容 3.12+ 对零宽断言的分组要求，这里用 re.findall 更稳。
#: 句子切分：中英文句末标点 + 换行。
#:
#: **必须保留句末标点**——疑问句判定完全依赖它：
#: "哪个数字大？" 是提问，"哪个数字大" 会被当成事实存进记忆库。
#: 早期版本用 ``[^。！？!?；;\n]+`` 把标点丢掉了，于是
#: ``endswith("？")`` 这条判断从来没生效过，问句被大量写成"事实"
#: （实测用户库里存过「今晚的星空是什么样」「这张图是什么颜色」）。
_SENTENCE_RE = re.compile(r"[^。！？!?；;\n]+[。！？!?；;]?")

#: 入库时去掉的句末标点（判定时保留，存的时候不留）
_TRAILING_PUNCT = "。！？!?；;，,、 "

#: 中文判定（用于识别"根本没有中文"的乱码串）
_HAS_CJK = re.compile(r"[一-鿿]")

# 纯语气 / 寒暄 / 指令（去掉标点空白后整句匹配即丢弃）
_NOISE_PATTERNS = (
    re.compile(r"^(嗯+|哦+|啊+|哈+|呵+|唉+|喂+|好的?|行|ok|OK|收到|明白|了解|"
               r"谢谢|多谢|再见|拜拜|晚安|早安|你好|在吗|在不在|没事|算了)+$"),
    re.compile(r"^[\W_]+$"),                       # 纯标点/表情/空白
)

# 疑问句：句尾语气词或疑问词（问句不是关于用户的事实陈述）。
# 注意「怎么样」必须整体列出——它以「样」结尾，单靠「怎么」匹配不到。
_QUESTION_TAIL = re.compile(
    r"(怎么样|怎么着|怎样|怎么|如何|什么|多少|哪里|哪儿|谁|为什么|为啥|咋|"
    r"吗|呢|吧|么|嘛)$"
)

# 疑问词：出现在句中**任意位置**都算提问（不只是句尾）。
# 实测「今晚的星空是什么样」「为什么这么说话」「我什么时候可以…」
# 都是不带问号的疑问句，只看句尾会全部漏掉。
_QUESTION_WORD = re.compile(
    r"什么|怎么|为什么|为啥|如何|哪里|哪儿|多少|哪个|哪些|哪种|多大|几点|"
    r"谁|是否|难道|有没有|要不要|行不行"
)

# 指令性句子：用户在**要求助手做事**，不是陈述自己的事实。
# 这类句子存进记忆库等于让角色"记住用户下过的命令"，回答会跑偏。
_INSTRUCTION = re.compile(
    r"(回答我|回答一下|再说一遍|重复一遍|重复一次|讲讲|说说|解释一下|翻译一下|"
    r"帮我|给我|替我|告诉我|教我|读一下|念一下|搜一下|查一下)"
)

# 第二人称/指令性句子：问的是助手或要求助手做事，不是关于用户的事实。
# 典型误判："你叫什么名字"、"你能帮我写个诗吗"——都含「我」字，但主语义
# 指向助手，若不清除会污染记忆库（角色会"记住"用户问过它名字）。
_ADDRESSED_TO_ASSISTANT = re.compile(
    r"^(你|您|你们)|"
    r"^(帮我|给我|替我|告诉我|教我|帮我看看|你说|你觉得|你认为|你能|你会|你可以)|"
    r"(你是|你是谁|你叫|你会不会|你能不能)"
)

# 自我陈述：主语为「我」的断言句，是记忆的主要来源
_SELF_STATEMENT = re.compile(
    r"我(?!们)(?:"
    r"很|最|特别|超|挺|有点|不太|不|也|还|就|一直|通常|平常|平时|每天|经常|总是|从不|偶尔|"
    r")*(?:"
    r"喜欢|爱|讨厌|烦|怕|害怕|担心|想要|想|希望|习惯|需要|重视|在意|"
    r"是|叫|在|住|来自|今年|的|会|能|不会|不能|有|养|做|学|从事|"
    r"吃|喝|看|听|玩|用|去|买|觉得|认为|感觉|讨厌"
    r")"
)

# 分类词表（先判 preference → relationship → event → 兜底 fact）
_PREFERENCE_WORDS = (
    "喜欢", "爱", "讨厌", "烦", "怕", "害怕", "偏好", "习惯", "受不了",
    "最想", "想要", "希望", "在意", "重视", "忌口", "过敏",
)
_RELATIONSHIP_WORDS = (
    "朋友", "同事", "同学", "家人", "爸爸", "妈妈", "父亲", "母亲",
    "儿子", "女儿", "老公", "老婆", "男朋友", "女朋友", "对象",
    "室友", "老板", "领导", "老师", "师父", "师傅",
)

#: 单字亲属称谓：中文里几乎只指亲属，且常以「我妈」「我爸」形式出现，
#: 漏掉会导致这类记忆被误判为 event（如「我妈上周来看我」）。
#:
#: 但**不能无条件命中**：「你妈」「他妈」说的是**别人**的亲属（还常出现在
#: 骂人话里），命中会把「我可以操你妈」判成 relationship——
#: 实测用户库里就是这样存的。所以排除前面是「你/他/她/它」的情况。
_KINSHIP_SINGLE = re.compile(r"(?<![你他她它])[爸妈爹娘姨舅叔伯爷奶哥姐弟妹]")

#: 亲属称谓前面是这些字时，说的是别人的亲属，不算用户的亲属关系
_OTHERS_PRONOUNS = ("你", "他", "她", "它")
_EVENT_WORDS = (
    "昨天", "今天", "明天", "上周", "下周", "上次", "那次", "刚才", "最近",
    "去了", "做了", "见了", "吃了", "买了", "开始", "结束", "加班", "出差",
    "考试", "面试", "搬家", "旅行", "生日", "生病", "放假",
)

# 情感强度修饰词：命中则提高重要性（用户主动强调的内容更值得记住）
_INTENSIFIERS = ("很", "最", "特别", "非常", "超级", "超", "极其", "格外", "真的", "一直")

# 具体信息标记：数字、专有名词迹象（英文/书名号/引号）说明信息密度高
_CONCRETE_RE = re.compile(r"\d|[A-Za-z]{2,}|[《「『\"'（(][^》」』\"'）)]{2,}")


@dataclass(frozen=True)
class Candidate:
    """一条候选记忆（尚未入库，``id`` 由仓库在 add 时分配）。"""

    content: str
    kind: str
    importance: float
    source_message_id: str | None = None
    source_offset: int | None = None


def _squash(text: str) -> str:
    """去掉全部标点与空白，用于噪声判定。"""
    return re.sub(r"[\s\W_]+", "", text)


def normalize_for_dedup(text: str) -> str:
    """归一化：去标点空白并转小写，仅用于相似度计算。"""
    return _squash(text).lower()


def _bigrams(text: str) -> set[str]:
    """字符二元组集合。中文无词边界，bigram 是免分词的稳定近似。"""
    if len(text) < 2:
        return {text} if text else set()
    return {text[i : i + 2] for i in range(len(text) - 1)}


def similarity(a: str, b: str) -> float:
    """两段文本的 bigram Jaccard 相似度（0.0-1.0）。"""
    na, nb = normalize_for_dedup(a), normalize_for_dedup(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    ga, gb = _bigrams(na), _bigrams(nb)
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / len(ga | gb)


def _is_noise(sentence: str) -> bool:
    """判断一句话是否不含可记忆信息。

    注意传入的句子**保留句末标点**——疑问句判定依赖它。
    """
    stripped = sentence.strip()
    if len(stripped) < MIN_LEN or len(stripped) > MAX_LEN:
        return True
    squashed = _squash(stripped)
    if not squashed:
        return True
    for pattern in _NOISE_PATTERNS:
        if pattern.match(squashed):
            return True
    # 乱码：既没有中文、又没有空格分隔（"dsadasd" / "213124" /
    # "FKVDSHJSAJDHJLK" / "ADASFBHVJASDFASKDJLHNAAIWPBGF..."）。
    # 实测这类串全都被当成"具体信息量高"的事实存进了用户记忆库。
    if not _HAS_CJK.search(squashed) and " " not in stripped:
        return True
    # 疑问句：用户在提问，不是在陈述自己
    if stripped.endswith(("？", "?")) or _QUESTION_TAIL.search(squashed):
        return True
    # 疑问词出现在句中任意位置也算提问（"今晚的星空是什么样"、
    # "为什么这么说话"、"我什么时候可以…" 都不带问号）
    if _QUESTION_WORD.search(squashed):
        return True
    # 指令性句子：用户在要求助手做事，不是陈述自己的事实
    if _INSTRUCTION.search(stripped):
        return True
    # 指向助手 / 指令性句子：语义主体不是用户自己
    if _ADDRESSED_TO_ASSISTANT.search(stripped):
        return True
    # 完全没有"我"的句子仍可能有价值（如"最近在学吉他"），但优先级低；
    # 这里保留，交给打分环节区分。
    return False


def _has_relationship(sentence: str) -> bool:
    """句子是否在讲亲属关系。

    关键：亲属称谓前面是「你/他/她/它」时，说的是**别人**的亲属，
    不能算用户的亲属关系（否则「我可以操你妈」会被判成 relationship）。
    """
    if _KINSHIP_SINGLE.search(sentence):
        return True
    for word in _RELATIONSHIP_WORDS:
        index = sentence.find(word)
        while index >= 0:
            prefix = sentence[index - 1] if index > 0 else ""
            if prefix not in _OTHERS_PRONOUNS:
                return True
            index = sentence.find(word, index + 1)
    return False


def _classify(sentence: str) -> str:
    """按命中词表判定记忆类型。"""
    if any(word in sentence for word in _PREFERENCE_WORDS):
        return "preference"
    if _has_relationship(sentence):
        return "relationship"
    if any(word in sentence for word in _EVENT_WORDS):
        return "event"
    return "fact"


def _score(sentence: str, kind: str) -> float:
    """候选重要性打分（0.0-1.0）。

    基线 0.5；自我陈述 +0.2（用户明确谈及自己是最强信号）；
    类型加成（偏好与关系比一般事实更影响角色回应方式）；
    情感强度修饰、具体信息量各 +0.05~0.1；长度适中的句子不额外惩罚。
    """
    score = 0.5
    if _SELF_STATEMENT.search(sentence):
        score += 0.2
    score += {"preference": 0.12, "relationship": 0.1, "event": 0.05}.get(kind, 0.0)
    if any(word in sentence for word in _INTENSIFIERS):
        score += 0.08
    if _CONCRETE_RE.search(sentence):
        score += 0.05
    return max(0.0, min(1.0, round(score, 3)))


def extract_candidates(
    messages: list[tuple[str, str]] | list[object],
    existing_texts: list[str] | tuple[str, ...] = (),
    *,
    limit: int = 20,
    dedup_threshold: float = DEFAULT_DEDUP_THRESHOLD,
    include_assistant: bool = False,
    known_locations: set[tuple[str, int]] | None = None,
) -> list[Candidate]:
    """从消息序列提炼候选记忆。

    :param messages: 消息列表。元素可以是 ``(role, content)`` 二元组，也可以是
        带 ``role`` / ``content`` 属性的对象（即 ``ChatMessage``）。
    :param existing_texts: 已入库记忆的正文，用于去重（避免重复提取）。
    :param limit: 最多返回条数（按重要性倒序）。
    :param dedup_threshold: 相似度阈值，超过即判重。
    :param include_assistant: 是否也从角色回复中提取。默认关闭——角色说的话
        属于角色设定，不属于「关于用户的事实」，混入会污染记忆库。
    :return: 按重要性倒序排列的候选，内部与外部均已去重。
    """
    # 延迟导入避免 services 层在 import 期依赖 core（两者都在 src 下，但
    # 保持 extract 模块可被独立测试）。
    pool: list[tuple[str, str | None]] = []
    for item in messages:
        if isinstance(item, (tuple, list)) and len(item) >= 2:
            role, content = str(item[0]), str(item[1])
        else:
            role = str(getattr(item, "role", ""))
            content = str(getattr(item, "content", ""))
        if role != "user" and not (include_assistant and role == "assistant"):
            continue
        pool.append((content, getattr(item, "id", None) or None))

    existing = [text for text in existing_texts if text]
    seen: list[str] = list(existing)
    candidates: list[Candidate] = []

    for message, message_id in pool:
        for match in _SENTENCE_RE.finditer(message):
            if message_id and known_locations and (message_id, match.start()) in known_locations:
                continue
            sentence = match.group(0).strip()
            # 判定用带标点的原句（疑问句识别依赖问号）
            if _is_noise(sentence):
                continue
            # 入库的正文去掉句末标点——记忆是"事实"，不是带问号的原话
            content = sentence.rstrip(_TRAILING_PUNCT).strip()
            if not content:
                continue
            # 与已有记忆、已选候选重复则跳过
            if any(
                similarity(content, other) >= dedup_threshold for other in seen
            ):
                continue
            kind = _classify(content)
            candidates.append(Candidate(content, kind, _score(content, kind), message_id, match.start()))
            seen.append(content)

    candidates.sort(key=lambda c: c.importance, reverse=True)
    return candidates[:limit]
