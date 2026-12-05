"""分组元信息测试：Agent 09 依据 SETTING_GROUPS 自动生成设置页分组。"""
from __future__ import annotations

from nexus_ai.services.settings import SCHEMA, SETTING_GROUPS
from nexus_ai.services.settings.schema import UI_CONSUMED_KEYS, V02_KEYS


class TestSettingGroups:
    def test_groups_shape(self):
        assert isinstance(SETTING_GROUPS, tuple)
        for entry in SETTING_GROUPS:
            assert isinstance(entry, tuple) and len(entry) == 3
            group_id, label, keys = entry
            assert isinstance(group_id, str) and group_id
            assert isinstance(label, str) and label
            assert isinstance(keys, tuple) and keys

    def test_all_group_keys_exist_in_schema(self):
        for _gid, _label, keys in SETTING_GROUPS:
            for key in keys:
                assert key in SCHEMA, f"分组引用了未注册的键 {key}"

    def test_all_schema_keys_are_grouped(self):
        grouped = {key for _gid, _label, keys in SETTING_GROUPS for key in keys}
        missing = set(SCHEMA) - grouped
        assert not missing, f"以下键未纳入任何分组：{sorted(missing)}"

    def test_no_duplicate_keys_across_groups(self):
        seen: set[str] = set()
        for _gid, _label, keys in SETTING_GROUPS:
            for key in keys:
                assert key not in seen, f"键 {key} 被重复分组"
                seen.add(key)

    def test_required_groups_present(self):
        group_ids = {gid for gid, _label, _keys in SETTING_GROUPS}
        for required in ("memory", "relationship", "simulation", "proactive", "chat"):
            assert required in group_ids

    def test_v02_keys_grouped(self):
        grouped = {key for _gid, _label, keys in SETTING_GROUPS for key in keys}
        for key in V02_KEYS:
            assert key in grouped, f"V0.2 键 {key} 未分组"

    def test_ui_consumed_keys_grouped(self):
        grouped = {key for _gid, _label, keys in SETTING_GROUPS for key in keys}
        for key in UI_CONSUMED_KEYS:
            assert key in grouped, f"UI 键 {key} 未分组"
