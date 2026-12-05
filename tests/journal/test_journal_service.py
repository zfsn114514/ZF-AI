"""JournalService 测试。"""
import pytest

from nexus_ai.services.journal import (
    InMemoryJournalRepository,
    JournalService,
    JsonFileJournalRepository,
    create_journal_service,
)


@pytest.fixture()
def journal():
    return JournalService(InMemoryJournalRepository())


def test_append_turn_same_day_appends_to_same_entry(journal):
    first = journal.append_turn("c1", "你吃了吗？", "吃了。", "2026-11-21T10:00:00")
    second = journal.append_turn("c1", "今天天气不错", "是啊。", "2026-11-21T15:00:00")
    assert first.id == second.id
    entries = journal.list_entries("c1")
    assert len(entries) == 1
    assert entries[0].content.count("\n") >= 1


def test_different_day_creates_new_entry(journal):
    a = journal.append_turn("c1", "早", "早", "2026-11-21T10:00:00")
    b = journal.append_turn("c1", "晚", "晚", "2026-11-22T10:00:00")
    assert a.id != b.id
    assert len(journal.list_entries("c1")) == 2


def test_content_is_first_person_past(journal):
    entry = journal.append_turn("c1", "你吃了吗？", "我吃了。", "2026-11-21T10:00:00")
    assert "我" in entry.content
    assert entry.content.startswith("今天")


def test_content_never_empty_even_without_model(journal):
    entry = journal.append_turn("c1", "", "", "2026-11-21T10:00:00")
    assert entry.content.strip()


def test_mood_mapping_positive(journal):
    entry = journal.append_turn(
        "c1", "今天真的很开心，谢谢你陪着我", "我也很高兴。", "2026-11-21T10:00:00"
    )
    assert entry.mood == "愉快"


def test_mood_mapping_negative(journal):
    entry = journal.append_turn(
        "c1", "今天好难过，感觉很糟糕", "抱抱。", "2026-11-21T10:00:00"
    )
    assert entry.mood == "低落"


def test_mood_mapping_neutral(journal):
    entry = journal.append_turn("c1", "书看了一半", "继续加油。", "2026-11-21T10:00:00")
    assert entry.mood == "平静"


def test_content_truncated_to_2000_chars_with_ellipsis(journal):
    """多轮累积超过 2000 字后：保留最近内容并加「……」前缀。"""
    for i in range(80):
        journal.append_turn(
            "c1", f"第{i}轮他问了很长的一段话", f"第{i}轮我回答了很长的一段话",
            "2026-11-21T10:00:00",
        )
    entry = journal.list_entries("c1")[0]
    assert len(entry.content) <= 2000 + 2  # 「……」前缀
    assert entry.content.startswith("……")
    assert "第79轮" in entry.content  # 保留的是最近内容


def test_manual_entry(journal):
    entry = journal.add_manual("c1", "今天整理了花材。")
    assert entry.source == "manual"
    assert "整理了花材" in entry.content


def test_delete_entry(journal):
    entry = journal.append_turn("c1", "你好", "你好", "2026-11-21T10:00:00")
    journal.delete_entry(entry.id)
    assert journal.list_entries("c1") == []


def test_list_entries_respects_limit(journal):
    for day in range(1, 6):
        journal.append_turn("c1", f"第{day}天", "嗯", f"2026-11-{day:02d}T10:00:00")
    assert len(journal.list_entries("c1", limit=2)) == 2


def test_get_or_create_today_is_stable(journal):
    a = journal.get_or_create_today("c1", "2026-11-21T10:00:00")
    b = journal.get_or_create_today("c1", "2026-11-21T18:00:00")
    assert a.id == b.id


def test_narrator_override_is_used(journal):
    def narrator(character_id, user_text, assistant_text, mood, virtual_now):
        return "自定义叙述。"

    service = JournalService(InMemoryJournalRepository(), narrator=narrator)
    entry = service.append_turn("c1", "你好", "你好", "2026-11-21T10:00:00")
    assert entry.content == "自定义叙述。"


def test_broken_narrator_falls_back_to_template():
    def narrator(*args):
        raise RuntimeError("模型炸了")

    service = JournalService(InMemoryJournalRepository(), narrator=narrator)
    entry = service.append_turn("c1", "你好", "你好呀", "2026-11-21T10:00:00")
    assert entry.content.strip()
    assert "今天" in entry.content


def test_relationship_service_sentiment_is_used():
    class _Rel:
        def estimate_sentiment(self, text):
            return 0.9

    service = JournalService(InMemoryJournalRepository(), sentiment_service=_Rel())
    entry = service.append_turn("c1", "随便说点什么", "嗯", "2026-11-21T10:00:00")
    assert entry.mood == "愉快"


def test_json_backend_persists_across_instances(tmp_path):
    path = tmp_path / "journals.json"
    repo = JsonFileJournalRepository(path)
    service = JournalService(repo)
    service.append_turn("c1", "你好", "你好呀", "2026-11-21T10:00:00")

    reopened = JournalService(JsonFileJournalRepository(path))
    entries = reopened.list_entries("c1")
    assert len(entries) == 1
    assert "你好" in entries[0].content


def test_factory_uses_json_backend(tmp_path):
    service = create_journal_service(data_dir=tmp_path)
    service.append_turn("c1", "你好", "你好呀", "2026-11-21T10:00:00")
    assert (tmp_path / "journals.json").exists()
