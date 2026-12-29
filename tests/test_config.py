"""Unit tests for the configuration data model (Phase 1.1).

These tests focus purely on the data model behavior implemented in
`pandaplot.models.state.config`:
    * Defaults & serialization
    * Update / partial merges & coercion
    * Validation fallbacks (interval, tab size, font sizes)
    * Enum parsing (Theme)
    * Reset & cloning
    * Robustness against malformed / unknown input
"""
from __future__ import annotations

import pytest

from pandaplot.models.state.config import (
    CONFIG_VERSION,
    ApplicationConfig,
    LengthUnit,
    Theme,
)


def test_defaults_and_serialization_roundtrip():
    cfg = ApplicationConfig.default()
    d = cfg.to_dict()
    assert d["version"] == cfg.version
    assert d["appearance"]["theme"] in {t.value for t in Theme}
    # roundtrip via json
    json_text = cfg.to_json()
    loaded = ApplicationConfig.from_json(json_text)
    assert loaded.appearance.theme == cfg.appearance.theme
    assert loaded.editor.tab_size == 4


def test_update_basic_and_coercion():
    cfg = ApplicationConfig.default()
    cfg.update_from_mapping(
        {
            "auto_save": {"interval_seconds": -5, "enabled": False},  # invalid -> fallback 60
            "appearance": {"theme": "dark", "accent_color": "#FF0000"},
            "editor": {"word_wrap": "off", "tab_size": 100},  # wrap str -> False, tab capped to 16
        }
    )
    assert cfg.auto_save.enabled is False
    assert cfg.auto_save.interval_seconds == 60  # validated fallback
    assert cfg.appearance.theme == Theme.DARK
    assert cfg.appearance.accent_color == "#FF0000"
    assert cfg.editor.word_wrap is False
    assert cfg.editor.tab_size == 16  # upper bound applied


def test_update_bool_string_variants():
    cfg = ApplicationConfig.default()
    cfg.update_from_mapping({"editor": {"line_numbers": "NO"}})
    assert cfg.editor.line_numbers is False
    cfg.update_from_mapping({"editor": {"line_numbers": "yes"}})
    assert cfg.editor.line_numbers is True


def test_enum_name_and_value_parsing():
    cfg = ApplicationConfig.default()
    cfg.update_from_mapping({"appearance": {"theme": "light"}})  # by value
    assert cfg.appearance.theme == Theme.LIGHT
    cfg.update_from_mapping({"appearance": {"theme": "DARK"}})  # by name (case-insensitive via upper)
    assert cfg.appearance.theme == Theme.DARK


def test_invalid_enum_value_is_ignored():
    cfg = ApplicationConfig.default()
    original = cfg.appearance.theme
    cfg.update_from_mapping({"appearance": {"theme": "totally-unknown"}})
    assert cfg.appearance.theme == original  # unchanged


def test_unknown_sections_and_keys_are_ignored():
    cfg = ApplicationConfig.default()
    cfg.update_from_mapping(
        {
            "nonexistent": {"foo": 1},
            "appearance": {"non_key": 123, "theme": "system"},
        }
    )
    # Ensure nothing exploded and theme accepted
    assert cfg.appearance.theme == Theme.SYSTEM
    # Ensure no accidental attribute created
    assert not hasattr(cfg.appearance, "non_key")


def test_from_json_with_malformed_input_returns_default():
    malformed = "{ this is not valid json"  # missing closing brace
    cfg = ApplicationConfig.from_json(malformed)
    assert isinstance(cfg, ApplicationConfig)
    assert cfg.editor.tab_size == 4


def test_reset_defaults_restores_values():
    cfg = ApplicationConfig.default()
    cfg.update_from_mapping({"editor": {"tab_size": 8}, "appearance": {"theme": "dark"}})
    assert cfg.editor.tab_size == 8
    assert cfg.appearance.theme == Theme.DARK
    cfg.reset_defaults()
    assert cfg.editor.tab_size == 4
    assert cfg.appearance.theme == Theme.SYSTEM


def test_reset_defaults_restores_max_undo_levels():
    cfg = ApplicationConfig.default()
    cfg.update_from_mapping({"max_undo_levels": 50})
    cfg.reset_defaults()
    assert cfg.max_undo_levels == 10


def test_clone_is_deep_copy():
    cfg = ApplicationConfig.default()
    cloned = cfg.clone()
    assert cloned.to_dict() == cfg.to_dict()
    # mutate clone and ensure original not affected
    cloned.editor.tab_size = 2
    assert cfg.editor.tab_size == 4


@pytest.mark.parametrize(
    "input_value,expected",
    [
        ("true", True),
        ("False", False),
        ("ON", True),
        ("off", False),
        ("YES", True),
        ("no", False),
    ],
)
def test_bool_string_matrix(input_value: str, *, expected: bool):
    cfg = ApplicationConfig.default()
    cfg.update_from_mapping({"auto_save": {"enabled": input_value}})
    assert cfg.auto_save.enabled is expected


def test_font_size_validation_lower_bound():
    cfg = ApplicationConfig.default()
    cfg.update_from_mapping({"appearance": {"interface_font_size": 4, "editor_font_size": 5}})
    # Since invalid small ints get coerced -> validate ensures >=8 ( but update only sets ints )
    assert cfg.appearance.interface_font_size == 8
    assert cfg.appearance.editor_font_size == 8


def test_chart_display_measurement_unit_default_and_serialization():
    cfg = ApplicationConfig.default()
    assert cfg.chart_display.measurement_unit == LengthUnit.CM
    d = cfg.to_dict()
    assert d["chart_display"]["measurement_unit"] == "cm"


def test_chart_display_measurement_unit_update_by_value_and_name():
    cfg = ApplicationConfig.default()
    cfg.update_from_mapping({"chart_display": {"measurement_unit": "mm"}})
    assert cfg.chart_display.measurement_unit == LengthUnit.MM
    cfg.update_from_mapping({"chart_display": {"measurement_unit": "IN"}})
    assert cfg.chart_display.measurement_unit == LengthUnit.IN


def test_chart_display_measurement_unit_invalid_value_ignored():
    cfg = ApplicationConfig.default()
    original = cfg.chart_display.measurement_unit
    cfg.update_from_mapping({"chart_display": {"measurement_unit": "furlongs"}})
    assert cfg.chart_display.measurement_unit == original


def test_chart_display_measurement_unit_json_roundtrip():
    cfg = ApplicationConfig.default()
    cfg.chart_display.measurement_unit = LengthUnit.IN
    loaded = ApplicationConfig.from_json(cfg.to_json())
    assert loaded.chart_display.measurement_unit == LengthUnit.IN


def test_chart_display_validate_coerces_raw_name_string_not_just_value():
    """validate() must accept an enum *name* string (e.g. "IN"), not just a
    value string (e.g. "in"), for consistency with update_from_mapping's
    name-or-value parsing -- assigning a raw name directly and re-validating
    must not silently reset to the CM fallback."""
    cfg = ApplicationConfig.default()
    cfg.chart_display.measurement_unit = "IN"  # type: ignore[assignment]
    cfg.chart_display.validate()
    assert cfg.chart_display.measurement_unit == LengthUnit.IN


def test_reset_defaults_restores_chart_display():
    cfg = ApplicationConfig.default()
    default_chart_display = ApplicationConfig.default().chart_display
    cfg.chart_display.measurement_unit = LengthUnit.IN
    cfg.chart_display.dpi = 300
    assert cfg.chart_display.measurement_unit != default_chart_display.measurement_unit
    assert cfg.chart_display.dpi != default_chart_display.dpi

    cfg.reset_defaults()

    assert cfg.chart_display.measurement_unit == default_chart_display.measurement_unit
    assert cfg.chart_display.dpi == default_chart_display.dpi
    assert cfg.chart_display == default_chart_display


def test_max_undo_levels_round_trip_and_validation():
    cfg = ApplicationConfig.from_mapping({"max_undo_levels": "25"})
    assert cfg.max_undo_levels == 25
    assert ApplicationConfig.from_json(cfg.to_json()).max_undo_levels == 25

    cfg.update_from_mapping({"max_undo_levels": 0})
    assert cfg.max_undo_levels == 1
    cfg.update_from_mapping({"max_undo_levels": 5000})
    assert cfg.max_undo_levels == 1000


def test_invalid_max_undo_levels_keeps_default():
    cfg = ApplicationConfig.from_mapping({"max_undo_levels": True})
    assert cfg.max_undo_levels == 10


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), "nan", "-inf"])
def test_non_finite_numbers_keep_defaults(bad):
    cfg = ApplicationConfig.default()
    cfg.update_from_mapping({"chart_display": {"default_width_cm": bad, "dpi": bad}})
    defaults = ApplicationConfig.default().chart_display
    assert cfg.chart_display.default_width_cm == defaults.default_width_cm
    assert cfg.chart_display.dpi == defaults.dpi


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_max_undo_levels_keeps_default(bad):
    cfg = ApplicationConfig.default()
    cfg.update_from_mapping({"max_undo_levels": bad})
    assert cfg.max_undo_levels == ApplicationConfig.default().max_undo_levels


def test_infinity_literal_in_json_does_not_break_loading():
    cfg = ApplicationConfig.from_json('{"max_undo_levels": Infinity}')
    assert cfg.max_undo_levels == ApplicationConfig.default().max_undo_levels


def test_editor_defaults():
    editor = ApplicationConfig.default().editor
    assert (editor.word_wrap, editor.line_numbers, editor.tab_size) == (True, False, 4)
    assert ApplicationConfig.default().appearance.editor_font_size == 12


def test_reset_defaults_turns_line_numbers_off():
    cfg = ApplicationConfig.default()
    cfg.update_from_mapping({"editor": {"line_numbers": True, "word_wrap": False}})
    cfg.reset_defaults()
    assert cfg.editor.line_numbers is False
    assert cfg.editor.word_wrap is True


def test_line_numbers_round_trip_through_json():
    cfg = ApplicationConfig.default()
    cfg.update_from_mapping({"editor": {"line_numbers": True}})
    assert ApplicationConfig.from_json(cfg.to_json()).editor.line_numbers is True


def test_line_numbers_saved_before_editors_used_them_load_as_off():
    """Before 1.1.0 no editor read `editor.line_numbers`, and every saved config stored the old default True (#544)."""
    legacy = {"version": "1.0.0", "editor": {"word_wrap": False, "line_numbers": True, "tab_size": 8}}

    cfg = ApplicationConfig.from_mapping(legacy)

    assert (cfg.editor.word_wrap, cfg.editor.line_numbers, cfg.editor.tab_size) == (False, False, 8)
    assert legacy["editor"]["line_numbers"] is True
    assert cfg.version == CONFIG_VERSION


@pytest.mark.parametrize("version", [CONFIG_VERSION, "1.1.0", "1.10.0", "2.0"])
def test_line_numbers_saved_since_editors_use_them_are_kept(version):
    cfg = ApplicationConfig.from_mapping({"version": version, "editor": {"line_numbers": True}})
    assert cfg.editor.line_numbers is True


@pytest.mark.parametrize("data", [{}, {"version": None}, {"version": 1}, {"version": "not a version"}])
def test_config_without_a_readable_version_is_not_migrated(data):
    cfg = ApplicationConfig.from_mapping({**data, "editor": {"line_numbers": True}})
    assert cfg.editor.line_numbers is True
