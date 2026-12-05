"""Schema 校验与默认值测试（V0.1 覆盖 + V0.2 新增键与校验规则）。"""
from __future__ import annotations

import pytest

from nexus_ai.services.settings.schema import (
    QUIET_HOURS_PATTERN,
    SCHEMA,
    UI_CONSUMED_KEYS,
    V02_KEYS,
    all_defaults,
    describe,
    validate,
)


class TestDefaults:
    def test_ui_consumed_keys_all_have_defaults(self):
        """UI 消费的 6 个键必须全部注册且有默认值（V0.1 键不得删改）。"""
        for key in UI_CONSUMED_KEYS:
            assert key in SCHEMA, f"缺少 UI 消费键 {key}"
            assert SCHEMA[key].default is not None

    def test_defaults_match_ui_mocks(self):
        defaults = all_defaults()
        assert defaults["ui.theme"] == "dark"
        assert defaults["chat.temperature"] == pytest.approx(0.7)
        assert defaults["chat.max_tokens"] == 2048
        assert defaults["chat.streaming"] is True
        assert defaults["voice.enabled"] is True
        assert defaults["voice.auto_tts"] is True

    def test_v02_keys_registered_with_defaults(self):
        """V0.2 新增键全部存在且有默认值。"""
        for key in V02_KEYS:
            assert key in SCHEMA, f"缺少 V0.2 新键 {key}"
            assert SCHEMA[key].default is not None

    def test_v02_expected_defaults(self):
        defaults = all_defaults()
        assert defaults["memory.auto_extract"] is True
        assert defaults["memory.extract_limit"] == 5
        assert defaults["memory.inject_max_items"] == 8
        assert defaults["memory.inject_budget_tokens"] == 1200
        assert defaults["memory.min_importance"] == pytest.approx(0.3)
        assert defaults["relationship.enabled"] is True
        assert defaults["relationship.sensitivity"] == pytest.approx(1.0)
        assert defaults["simulation.enabled"] is True
        assert defaults["simulation.speed"] == pytest.approx(1.0)
        assert defaults["journal.auto_generate"] is True
        assert defaults["proactive.enabled"] is False
        assert defaults["proactive.max_per_day"] == 3
        assert defaults["proactive.quiet_hours"] == "23:00-08:00"
        assert defaults["chat.history_turns"] == 12

    def test_every_field_has_label_and_description(self):
        """UI 直接展示 label，中文说明不能为空。"""
        for key, f in SCHEMA.items():
            assert f.label, f"{key} 缺少 label"
            assert f.description, f"{key} 缺少中文说明"

    def test_ranges_declared(self):
        assert SCHEMA["memory.inject_max_items"].minimum == 0
        assert SCHEMA["memory.inject_max_items"].maximum == 30
        assert SCHEMA["memory.inject_budget_tokens"].minimum == 200
        assert SCHEMA["memory.inject_budget_tokens"].maximum == 8000
        assert SCHEMA["relationship.sensitivity"].maximum == 5.0
        assert SCHEMA["simulation.speed"].maximum == 24.0
        assert SCHEMA["proactive.max_per_day"].maximum == 20
        assert SCHEMA["chat.history_turns"].maximum == 50
        assert SCHEMA["proactive.quiet_hours"].pattern == QUIET_HOURS_PATTERN

    def test_describe_exportable(self):
        rows = {row["key"]: row for row in describe()}
        assert rows["ui.theme"]["choices"] == ["dark", "light"]
        assert rows["ui.language"]["requires_restart"] is True
        assert rows["chat.max_tokens"]["minimum"] == 1
        assert rows["memory.auto_extract"]["label"] == "自动提炼记忆"


class TestValidateClamp:
    def test_int_over_range_is_clamped_with_hint(self):
        """int 越界 → 钳制并返回提示（不抛错）。"""
        result = validate("memory.inject_max_items", 99)
        assert result.ok
        assert result.value == 30
        assert result.coerced
        assert "钳制" in result.reason

    def test_int_below_range_is_clamped(self):
        result = validate("memory.inject_max_items", -5)
        assert result.value == 0
        assert result.coerced

    def test_float_over_range_is_clamped(self):
        result = validate("chat.temperature", 5.0)
        assert result.ok
        assert result.value == pytest.approx(2.0)
        assert result.coerced

    def test_value_in_range_untouched(self):
        result = validate("memory.inject_max_items", 12)
        assert result.value == 12
        assert not result.coerced
        assert result.reason == ""

    def test_clamp_does_not_raise(self):
        """V0.2 红线：校验失败不抛异常给 UI。"""
        for key, value in (
            ("chat.temperature", "hot"),
            ("chat.max_tokens", [1]),
            ("ui.theme", "blue"),
            ("proactive.quiet_hours", "晚上"),
        ):
            result = validate(key, value)
            assert result.ok, key


class TestValidateBool:
    @pytest.mark.parametrize("raw", [1, "1", "true", "True", "TRUE", "yes", "on"])
    def test_truthy_inputs_normalized(self, raw):
        result = validate("memory.auto_extract", raw)
        assert result.ok
        assert result.value is True
        assert result.coerced

    @pytest.mark.parametrize("raw", [0, "0", "false", "False", "no", "off"])
    def test_falsy_inputs_normalized(self, raw):
        result = validate("memory.auto_extract", raw)
        assert result.ok
        assert result.value is False
        assert result.coerced

    def test_bool_kept_as_is(self):
        result = validate("memory.auto_extract", True)
        assert result.value is True
        assert not result.coerced

    def test_uninterpretable_bool_falls_back_to_default(self):
        result = validate("memory.auto_extract", "maybe")
        assert result.ok
        assert result.value is True  # 默认值
        assert result.coerced
        assert "回退默认值" in result.reason


class TestValidateStringPattern:
    def test_valid_quiet_hours_kept(self):
        result = validate("proactive.quiet_hours", "22:30-07:15")
        assert result.value == "22:30-07:15"
        assert not result.coerced

    def test_invalid_quiet_hours_falls_back_to_default(self):
        result = validate("proactive.quiet_hours", "晚上十点")
        assert result.value == "23:00-08:00"
        assert result.coerced
        assert "格式非法" in result.reason

    def test_invalid_theme_falls_back_to_default(self):
        result = validate("ui.theme", "blue")
        assert result.value == "dark"
        assert result.coerced


class TestValidateMisc:
    def test_none_means_reset(self):
        result = validate("chat.temperature", None)
        assert result.ok and result.value is None

    def test_numeric_string_accepted(self):
        assert validate("chat.max_tokens", "4096").value == 4096
        assert validate("chat.temperature", "0.5").value == pytest.approx(0.5)

    def test_bool_is_not_int(self):
        """bool 不得冒充 int 键（否则 True 变成 1）。"""
        result = validate("chat.max_tokens", True)
        assert result.value == 2048  # 回退默认值
        assert result.coerced

    def test_unknown_key_allowed_with_flag(self):
        result = validate("agent.custom.key", "anything")
        assert result.ok and result.unknown
