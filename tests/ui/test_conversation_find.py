from nexus_ai.ui.viewmodels.interfaces import ChatMessage
from nexus_ai.ui.widgets.chat_area import ChatArea


def test_search_dialog_selects_result(qtbot):
    from PySide6.QtCore import Qt
    from nexus_ai.ui.dialogs.history_find import HistoryFind
    area = ChatArea()
    qtbot.addWidget(area)
    area.load_history([ChatMessage(id="old", role="user", content="昨天的面试")])
    dialog = HistoryFind(area)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.query.setText("面试")
    assert "昨天的面试" in dialog.results.item(0).text()
    qtbot.keyClick(dialog.query, Qt.Key.Key_Return)
    assert dialog.result() == dialog.DialogCode.Accepted


def test_find_old_text_then_receive_new_message(qtbot):
    area = ChatArea()
    qtbot.addWidget(area)
    area.load_history([ChatMessage(id=str(i), role="user", content=f"原话{i}。") for i in range(45)])
    assert [m.id for m in area.find_text("原话0。")] == ["0"]
    assert area.reveal_message("0")
    assert "0" in area._bubbles
    area.add_message(ChatMessage(id="live", role="user", content="新消息"))
    assert len(area.find_text("原话")) == 45
    assert area.find_text("新消息")[0].id == "live"
