"""Tests for the registration of the default sidebar panels.

register_default_panels() is tested with stand-in panels, because building the
real ones needs a live AppContext; test_panel_inventory_goldens.py covers those.
The panels' own names, icons and conditions are read from their classes.
"""
from unittest.mock import Mock, call

import pytest

from pandaplot.gui.components.sidebar.panels import panel_setup_manager
from pandaplot.gui.components.sidebar.panels.panel_conditions import (
    always_visible,
    is_chart_tab_active,
    is_dataset_tab_active,
)
from pandaplot.gui.components.sidebar.panels.panel_setup_manager import DEFAULT_PANELS, PanelSetupManager
from pandaplot.gui.resources import icon_library


def _panel(**attributes):
    """A stand-in panel whose class defines `attributes`."""
    defaults = {"PANEL_NAME": "stand_in", "ICON_NAME": "folder", "VISIBLE_WHEN": always_visible}
    return type("StandInPanel", (), {**defaults, **attributes})()


def test_default_panels_keep_their_order_names_and_conditions():
    assert [(panel.PANEL_NAME, panel.VISIBLE_WHEN) for panel in DEFAULT_PANELS] == [
        ("explorer", always_visible),
        ("search", always_visible),
        ("transform", is_dataset_tab_active),
        ("preprocessing", is_dataset_tab_active),
        ("analysis", is_dataset_tab_active),
        ("descriptive", is_dataset_tab_active),
        ("statistics", is_dataset_tab_active),
        ("signal", is_dataset_tab_active),
        ("chart_properties", is_chart_tab_active),
        ("fit", is_chart_tab_active),
        ("chart_analysis", is_chart_tab_active),
        ("chart_signal", is_chart_tab_active),
        ("chart_transform", is_chart_tab_active),
    ]


@pytest.mark.parametrize("panel_class", DEFAULT_PANELS, ids=lambda panel_class: panel_class.__name__)
def test_every_default_panel_has_a_bundled_icon(panel_class):
    assert panel_class.ICON_NAME
    assert icon_library.icon_svg(panel_class.ICON_NAME)


def test_register_default_panels_builds_each_panel_with_the_app_context(monkeypatch):
    first, second = _panel(PANEL_NAME="first"), _panel(PANEL_NAME="second")
    classes = (Mock(return_value=first), Mock(return_value=second))
    monkeypatch.setattr(panel_setup_manager, "DEFAULT_PANELS", classes)
    manager = PanelSetupManager(app_context=Mock())

    manager.register_default_panels()

    assert [info["panel"] for info in manager.panels] == [first, second]
    for panel_class in classes:
        panel_class.assert_called_once_with(manager.app_context)


def test_register_panel_reads_everything_from_the_panel_class():
    panel = _panel(PANEL_NAME="chart_signal", ICON_NAME="waveform", VISIBLE_WHEN=is_chart_tab_active)
    manager = PanelSetupManager(app_context=Mock())

    manager.register_panel(panel)

    assert manager.panels == [
        {"panel": panel, "name": "chart_signal", "icon_name": "waveform", "visibility_condition": is_chart_tab_active},
    ]


@pytest.mark.parametrize("attribute", ["PANEL_NAME", "ICON_NAME"])
@pytest.mark.parametrize("value", [None, ""])
def test_register_panel_rejects_a_missing_name_or_icon(attribute, value):
    manager = PanelSetupManager(app_context=Mock())

    with pytest.raises(ValueError, match=f"StandInPanel does not define {attribute}"):
        manager.register_panel(_panel(**{attribute: value}))

    assert manager.panels == []


def test_add_panels_passes_name_icon_condition_and_order_on():
    manager = PanelSetupManager(app_context=Mock())
    explorer = _panel(PANEL_NAME="explorer", ICON_NAME="folder")
    fit = _panel(PANEL_NAME="fit", ICON_NAME="function", VISIBLE_WHEN=is_chart_tab_active)
    manager.register_panel(explorer)
    manager.register_panel(fit)
    sidebar, panel_manager = Mock(), Mock()

    manager.add_panels(sidebar, panel_manager)

    assert sidebar.add_panel.call_args_list == [
        call("explorer", explorer, icon_name="folder"), call("fit", fit, icon_name="function"),
    ]
    assert panel_manager.register_conditional_panel.call_args_list == [
        call("explorer", always_visible, 0), call("fit", is_chart_tab_active, 1),
    ]
    panel_manager.evaluate_panel_visibility.assert_called_once_with()
