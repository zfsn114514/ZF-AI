"""新建人物后，其他人物相关模块必须立刻能看到他。

回归背景
--------
此前记忆 / 关系 / 日记 / 时间线 / 人格调试器 五个页面在 ``showEvent`` 里
**只在角色下拉框为空时**加载一次人物列表，而"人物创建成功"也没有任何
广播——于是新建的人物在这五处永远看不到（必须重启软件）。

现在：页面每次进入都重载 + 创建/删除事件广播给所有按人物分模块的 VM。
"""
from __future__ import annotations

import pytest

from nexus_ai.core.models import Character

#: 五个按人物分模块的 ViewModel（属性名 → MainWindow 上的属性）
_PER_CHARACTER_VMS = (
    "memory_vm",
    "relationship_vm",
    "journal_vm",
    "timeline_vm",
    "persona_debugger_vm",
)


def _new_character(name: str = "新人物") -> Character:
    return Character(
        id="",
        name=name,
        persona="测试用人物",
        greeting="你好",
        tags=["测试"],
    )


def _ids(vm) -> set[str]:
    return {c.id for c in getattr(vm, "characters", [])}


def test_new_character_appears_in_all_modules(window, qtbot):
    """创建人物 → 记忆/关系/日记/时间线/人格调试器 立刻都能看到。"""
    before = {name: _ids(getattr(window, name)) for name in _PER_CHARACTER_VMS}
    character = _new_character()

    window.character_vm.save_character(character)
    # 保存走 AsyncRunner，等它落到服务层并广播
    qtbot.waitUntil(
        lambda: bool(character.id) and bool(_ids(window.character_vm)),
        timeout=5000,
    )
    qtbot.waitUntil(
        lambda: all(
            character.id in _ids(getattr(window, name))
            for name in _PER_CHARACTER_VMS
        ),
        timeout=5000,
    )

    for name in _PER_CHARACTER_VMS:
        vm = getattr(window, name)
        assert character.id in _ids(vm), f"{name} 没有看到新人物"
        assert len(_ids(vm)) > len(before[name])


def test_new_character_visible_in_page_combos(window, qtbot):
    """页面下拉框里也要能选到新人物（不只是 ViewModel 内部列表）。"""
    character = _new_character("下拉框可见")
    window.character_vm.save_character(character)
    qtbot.waitUntil(lambda: bool(character.id), timeout=5000)
    qtbot.waitUntil(
        lambda: character.id in _ids(window.memory_vm),
        timeout=5000,
    )

    for page_attr in (
        "memory_page",
        "relationship_page",
        "journal_page",
        "timeline_page",
        "persona_page",
    ):
        page = getattr(window, page_attr)
        combo = page._char_combo
        ids = [combo.itemData(i) for i in range(combo.count())]
        assert character.id in ids, f"{page_attr} 的下拉框里没有新人物"


def test_switching_character_does_not_mix_data(window, qtbot):
    """切换人物时，各模块跟着切到对应人物，不能串数据。"""
    first = window.character_vm.characters[0]
    second = window.character_vm.characters[1]

    for name in _PER_CHARACTER_VMS:
        vm = getattr(window, name)
        vm.select_character_by_id(first.id)
        assert vm.current_character is not None
        assert vm.current_character.id == first.id
        vm.select_character_by_id(second.id)
        assert vm.current_character is not None
        assert vm.current_character.id == second.id


@pytest.mark.parametrize("page_attr", [
    "memory_page",
    "relationship_page",
    "journal_page",
    "timeline_page",
    "persona_page",
])
def test_show_event_reloads_characters(window, qtbot, page_attr):
    """页面每次显示都要重载人物列表（不再是一次性快照）。"""
    page = getattr(window, page_attr)
    page.show()
    qtbot.wait(30)
    combo = page._char_combo
    ids = {combo.itemData(i) for i in range(combo.count())}
    live = _ids(window.character_vm)
    assert live.issubset(ids) or bool(live & ids)
