"""记忆提取的质量回归。

背景：用户真实记忆库里 34 条记忆大半是垃圾——

* 问句被当成事实：「今晚的星空是什么样」「这张图是什么颜色」
* 乱码被当成"具体信息量高"的事实：「dsadasd」「213124」「FKVDSHJSAJDHJLK」
* 骂人话被判成 relationship：「我可以操你妈」（因为含"妈"字）

根因有三处：切句时丢掉了句末标点（问号判定因此从未生效）、没有乱码过滤、
单字亲属称谓无条件命中。
"""
from __future__ import annotations

from nexus_ai.services.memory.extract import extract_candidates


def _contents(messages):
    return [c.content for c in extract_candidates(messages, [])]


def _kinds(messages):
    return [c.kind for c in extract_candidates(messages, [])]


class TestQuestionsAreNotMemories:
    def test_question_with_question_mark(self):
        assert _contents([("user", "9.11 和 9.8 哪个数字大？")]) == []

    def test_question_with_question_mark_and_followup(self):
        """问号在句中时，切句必须把它留在前半句上。"""
        assert _contents([("user", "哪个数字大？请解释一下。")]) == []

    def test_question_without_question_mark(self):
        assert _contents([("user", "今晚的星空是什么样")]) == []

    def test_why_question(self):
        assert _contents([("user", "为什么这么说话")]) == []

    def test_when_question(self):
        assert _contents([("user", "我什么时候可以放假")]) == []

    def test_which_question(self):
        assert _contents([("user", "这张图是什么颜色")]) == []

    def test_wh_question_is_dropped(self):
        assert _contents([("user", "今天天气怎么样")]) == []


class TestGarbageIsNotMemories:
    def test_latin_gibberish(self):
        assert _contents([("user", "dsadasd")]) == []

    def test_digits_only(self):
        assert _contents([("user", "213124")]) == []

    def test_long_latin_blob(self):
        assert _contents([("user", "FKVDSHJSAJDHJLK")]) == []

    def test_pinyin(self):
        assert _contents([("user", "shuohua")]) == []


class TestInstructionsAreNotMemories:
    def test_answer_me(self):
        assert _contents([("user", "认真回答我的问题")]) == []

    def test_explain_it(self):
        assert _contents([("user", "解释一下刚才那句话")]) == []


class TestKinshipClassification:
    def test_others_mother_is_not_my_relationship(self):
        """「你妈」说的是别人的妈，不能判成用户的亲属关系。"""
        kinds = _kinds([("user", "我可以操你妈")])
        assert kinds == ["fact"], kinds

    def test_my_mother_is_relationship(self):
        kinds = _kinds([("user", "我妈上周来看我了")])
        assert kinds == ["relationship"], kinds

    def test_cousin_brother_is_relationship(self):
        kinds = _kinds([("user", "我表哥下个月结婚")])
        assert kinds == ["relationship"], kinds


class TestStoredContent:
    def test_no_trailing_punctuation(self):
        contents = _contents([("user", "我特别喜欢喝热可可。")])
        assert contents == ["我特别喜欢喝热可可"]

    def test_real_facts_survive(self):
        contents = _contents(
            [
                ("user", "我最近特别喜欢喝美式咖啡，每天都要来一杯"),
                ("user", "我养了一只猫叫团子"),
                ("user", "我对花生过敏"),
            ]
        )
        assert any("美式咖啡" in c for c in contents)
        assert any("团子" in c for c in contents)
        assert any("花生过敏" in c for c in contents)
