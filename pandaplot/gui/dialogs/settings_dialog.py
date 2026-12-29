"""
Modern Settings dialog for the pandaplot application.
Provides a user interface for changing application preferences with modern PySide6 styling.
"""

from typing import Any, override

from PySide6.QtCore import Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from pandaplot.commands.app.change_settings_command import ChangeSettingsCommand
from pandaplot.gui.components.common.drop_down_combo_box import DropDownComboBox
from pandaplot.gui.components.common.number_input import DecimalInput, IntegerInput
from pandaplot.gui.core.widget_extension import PDialog
from pandaplot.models.events.event_types import ConfigEvents
from pandaplot.models.state.config import (
    MAX_CHART_HEIGHT_CM,
    MAX_CHART_WIDTH_CM,
    MIN_CHART_HEIGHT_CM,
    MIN_CHART_WIDTH_CM,
    ApplicationConfig,
    LengthUnit,
)
from pandaplot.services.config.config_manager import ConfigManager
from pandaplot.services.theme.theme_manager import ThemeManager
from pandaplot.utils.length_units import (
    from_cm,
    quantize_cm,
    to_cm,
    unit_bounds,
    unit_decimals,
    unit_step,
    unit_suffix,
)

THEME_DISPLAY = {
    "light": "Light",
    "dark": "Dark",
    "system": "Auto (System)"
}
THEME_REVERSE = {v: k for k, v in THEME_DISPLAY.items()}

UNIT_DISPLAY = {
    "cm": "Centimeters (cm)",
    "mm": "Millimeters (mm)",
    "in": "Inches (in)",
}
UNIT_REVERSE = {v: k for k, v in UNIT_DISPLAY.items()}


class SettingsDialog(PDialog):
    """Modern settings dialog for configuring application preferences."""
    
    settings_changed = Signal(dict)  # Emitted when settings are applied
    
    def __init__(self, app_context, parent=None):
        super().__init__(app_context=app_context, parent=parent)
        self.original_settings: dict[str, Any] = {}
        self.current_settings: dict[str, Any] = {}
        self._config_manager = self.app_context.get_manager(ConfigManager)
        self._applying = False  # guard to prevent feedback loops
        self._chart_size_unit = LengthUnit.CM
        # Exact centimeter defaults as last loaded/saved -- kept separately
        # from current_settings["chart_width"/"chart_height"], which is
        # quantized to the display unit's precision (see load_current_settings)
        # and would otherwise silently degrade these on every Apply, even
        # when the user never touched the size fields.
        self._chart_width_raw_cm = 20.0
        self._chart_height_raw_cm = 15.0

        self._initialize()
        self.load_current_settings()
    
    @override
    def _init_ui(self):
        """Set up the user interface."""
        self.setWindowTitle("Application Settings")
        self.setModal(True)
        self.resize(700, 500)
        self.setMinimumSize(650, 450)
        
        
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(15)
        
        # Header
        self.create_header(layout)
        
        # Tab widget
        self.tab_widget = QTabWidget()
        layout.addWidget(self.tab_widget)

        # Create tabs
        self.create_general_tab()
        self.create_appearance_tab()
        self.create_editor_tab()

        # Buttons
        self.create_buttons(layout)

    @override
    def _apply_theme(self):
        """Apply theme-specific styling to all components."""
        theme_manager = self.app_context.get_manager(ThemeManager)
        palette = theme_manager.get_surface_palette()
        
        # Get theme-appropriate colors
        card_bg = palette.get("card_bg", "#f8f9fa")
        card_hover = palette.get("card_hover", "#e9ecef")
        card_border = palette.get("card_border", "#dee2e6")
        base_fg = palette.get("base_fg", "#000000")
        secondary_fg = palette.get("secondary_fg", "#555555")
        
        # Apply main dialog styling
        self.setStyleSheet(f"""
            QDialog {{
                background-color: {card_bg};
                color: {base_fg};
            }}
            QTabWidget::pane {{
                border: 1px solid {card_border};
                border-radius: 6px;
                background-color: {card_bg};
                margin-top: -1px;
            }}
            QTabBar::tab {{
                background-color: {card_hover};
                border: 1px solid {card_border};
                border-bottom: none;
                border-radius: 6px 6px 0 0;
                padding: 8px 16px;
                margin-right: 2px;
                font-weight: bold;
                color: {base_fg};
            }}
            QTabBar::tab:selected {{
                background-color: {card_bg};
                border-bottom: 1px solid {card_bg};
            }}
            QTabBar::tab:hover:!selected {{
                background-color: {card_bg};
            }}
            QGroupBox {{
                font-weight: bold;
                border: 1px solid {card_border};
                border-radius: 6px;
                margin-top: 10px;
                padding-top: 10px;
                background-color: {card_bg};
                color: {base_fg};
            }}
            QGroupBox::title {{
                subcontrol-origin: margin;
                subcontrol-position: top left;
                padding: 0 8px;
                background-color: {card_bg};
                color: {secondary_fg};
            }}
            QLabel {{
                color: {base_fg};
            }}
            QCheckBox {{
                color: {base_fg};
            }}
            QScrollArea {{
                border: none;
                background-color: {card_bg};
            }}
            QScrollArea > QWidget > QWidget {{
                background-color: {card_bg};
            }}
        """)
        
        # Apply styling to button frame
        self.button_frame.setStyleSheet(f"""
            QFrame {{
                background-color: {card_bg};
                border: 1px solid {card_border};
                border-radius: 6px;
            }}
        """)
        
        # Apply styling to header labels
        self.title_label.setStyleSheet(f"font-size:18px; font-weight:600; color: {base_fg};")
        self.subtitle_label.setStyleSheet(f"color: {secondary_fg};")

    def create_header(self, parent_layout: QVBoxLayout):
        """Create dialog header area."""
        header_box = QFrame()
        hb_layout = QVBoxLayout(header_box)
        self.title_label = QLabel("Application Settings")
        self.subtitle_label = QLabel("Adjust preferences for appearance, editing and behavior")
        hb_layout.addWidget(self.title_label)
        hb_layout.addWidget(self.subtitle_label)
        parent_layout.addWidget(header_box)

    def create_general_tab(self):
        """Create general settings tab with auto-save options."""
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(15)

        autosave_group = QGroupBox("Auto Save")
        ag_layout = QVBoxLayout(autosave_group)
        self.auto_save_check = QCheckBox("Enable automatic project saving")
        ag_layout.addWidget(self.auto_save_check)
        interval_layout = QHBoxLayout()
        interval_layout.addWidget(QLabel("Interval:"))
        self.auto_save_interval = IntegerInput()
        self.auto_save_interval.setRange(10, 3600)
        self.auto_save_interval.setSuffix(" s")
        self.auto_save_interval.setSingleStep(10)
        interval_layout.addWidget(self.auto_save_interval)
        interval_layout.addStretch()
        ag_layout.addLayout(interval_layout)
        layout.addWidget(autosave_group)

        # Chart display group (preview settings like DPI)
        chart_group = QGroupBox("Chart Display Settings")
        cd_layout = QVBoxLayout(chart_group)
        
        # DPI setting
        dpi_layout = QHBoxLayout()
        self._dpi_label = QLabel("Preview DPI:")
        dpi_layout.addWidget(self._dpi_label)
        self.chart_dpi_spin = IntegerInput()
        self.chart_dpi_spin.setRange(50, 600)
        self.chart_dpi_spin.setSingleStep(10)
        self.chart_dpi_spin.setSuffix(" dpi")
        self.chart_dpi_spin.setValue(100)  # default fallback; overwritten when loading settings
        self.chart_dpi_spin.setToolTip("Chart resolution for previews and exports")
        dpi_layout.addWidget(self.chart_dpi_spin)
        dpi_layout.addStretch()
        cd_layout.addLayout(dpi_layout)
        
        # Measurement unit
        unit_layout = QHBoxLayout()
        self._unit_label = QLabel("Measurement unit:")
        unit_layout.addWidget(self._unit_label)
        self.chart_unit_combo = DropDownComboBox()
        self.chart_unit_combo.addItems(list(UNIT_DISPLAY.values()))
        self.chart_unit_combo.setToolTip("Unit used to display chart width/height")
        self.chart_unit_combo.currentTextChanged.connect(self._on_chart_unit_combo_changed)
        unit_layout.addWidget(self.chart_unit_combo)
        unit_layout.addStretch()
        cd_layout.addLayout(unit_layout)

        # Default chart size
        size_layout = QHBoxLayout()
        self._size_label = QLabel("Default size:")
        size_layout.addWidget(self._size_label)
        self.chart_width_spin = DecimalInput()
        self.chart_width_spin.setRange(MIN_CHART_WIDTH_CM, MAX_CHART_WIDTH_CM)
        self.chart_width_spin.setDecimals(1)
        self.chart_width_spin.setValue(20)
        self.chart_width_spin.setSuffix(" cm")
        self.chart_width_spin.setToolTip("Default chart width")
        size_layout.addWidget(self.chart_width_spin)

        self._multiply_label = QLabel("×")
        size_layout.addWidget(self._multiply_label)

        self.chart_height_spin = DecimalInput()
        self.chart_height_spin.setRange(MIN_CHART_HEIGHT_CM, MAX_CHART_HEIGHT_CM)
        self.chart_height_spin.setDecimals(1)
        self.chart_height_spin.setValue(15)
        self.chart_height_spin.setSuffix(" cm")
        self.chart_height_spin.setToolTip("Default chart height")
        size_layout.addWidget(self.chart_height_spin)
        size_layout.addStretch()
        cd_layout.addLayout(size_layout)

        layout.addWidget(chart_group)

        layout.addStretch()
        self.tab_widget.addTab(tab, "General")

    def _on_chart_unit_combo_changed(self, _text: str):
        self._apply_chart_size_unit(UNIT_REVERSE.get(self.chart_unit_combo.currentText(), "cm"))

    def _apply_chart_size_unit(self, unit_value: str):
        """Reconfigure the default-size spin boxes for `unit_value`
        ("cm"/"mm"/"in"), converting their currently-displayed value from
        whatever unit they were previously showing so the underlying
        centimeter quantity doesn't silently change."""
        new_unit = LengthUnit(unit_value)
        old_unit = self._chart_size_unit
        width_cm = to_cm(self.chart_width_spin.value(), old_unit)
        height_cm = to_cm(self.chart_height_spin.value(), old_unit)
        self._chart_size_unit = new_unit

        for spin, min_cm, max_cm in (
            (self.chart_width_spin, MIN_CHART_WIDTH_CM, MAX_CHART_WIDTH_CM),
            (self.chart_height_spin, MIN_CHART_HEIGHT_CM, MAX_CHART_HEIGHT_CM),
        ):
            lo, hi = unit_bounds(min_cm, max_cm, new_unit)
            spin.setDecimals(unit_decimals(new_unit))
            spin.setRange(lo, hi)
            spin.setSingleStep(unit_step(new_unit))
            spin.setSuffix(unit_suffix(new_unit))

        self.chart_width_spin.setValue(from_cm(width_cm, new_unit))
        self.chart_height_spin.setValue(from_cm(height_cm, new_unit))

    def create_appearance_tab(self):
        """Create the appearance settings tab with scroll area to avoid clipping."""
        tab = QWidget()
        outer_layout = QVBoxLayout(tab)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        outer_layout.addWidget(scroll)

        container = QWidget()
        cont_layout = QVBoxLayout(container)
        cont_layout.setContentsMargins(20, 20, 20, 20)
        cont_layout.setSpacing(15)

        # Theme group
        theme_group = QGroupBox("Theme and Colors")
        theme_layout = QVBoxLayout(theme_group)
        theme_selection_layout = QHBoxLayout()
        theme_selection_layout.addWidget(QLabel("Application theme:"))
        self.theme_combo = DropDownComboBox()
        self.theme_combo.addItems(["Light", "Dark", "Auto (System)"])
        self.theme_combo.setCurrentText("Auto (System)")
        self.theme_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.theme_combo.setMinimumWidth(220)
        self.theme_combo.setToolTip("Select application theme (Light / Dark / Auto)")
        theme_selection_layout.addWidget(self.theme_combo)
        theme_selection_layout.addStretch()
        theme_layout.addLayout(theme_selection_layout)
        accent_layout = QHBoxLayout()
        accent_layout.addWidget(QLabel("Accent color:"))
        self.accent_color_btn = QPushButton()
        self.accent_color_btn.setFixedSize(70, 30)
        # Shows only a color swatch, so name it for assistive tech.
        self.accent_color_btn.setAccessibleName("Accent color")
        self.accent_color_btn.setToolTip("Choose the accent color")
        initial_accent_color = (
            self._config_manager.config.appearance.accent_color
            if self._config_manager is not None
            else ApplicationConfig.default().appearance.accent_color
        )
        self.accent_color_btn.setStyleSheet(
            f"background-color: {initial_accent_color}; border-radius: 4px;"
        )
        self.accent_color_btn.clicked.connect(self.choose_accent_color)
        accent_layout.addWidget(self.accent_color_btn)
        accent_layout.addStretch()
        theme_layout.addLayout(accent_layout)
        cont_layout.addWidget(theme_group)

        # Font group
        font_group = QGroupBox("Fonts")
        font_layout = QVBoxLayout(font_group)
        interface_font_layout = QHBoxLayout()
        interface_font_layout.addWidget(QLabel("Interface font size:"))
        self.interface_font_size = IntegerInput()
        self.interface_font_size.setRange(8, 36)
        self.interface_font_size.setValue(12)
        self.interface_font_size.setSuffix(" pt")
        interface_font_layout.addWidget(self.interface_font_size)
        interface_font_layout.addStretch()
        font_layout.addLayout(interface_font_layout)
        editor_font_layout = QHBoxLayout()
        editor_font_layout.addWidget(QLabel("Editor font size:"))
        self.editor_font_size = IntegerInput()
        self.editor_font_size.setRange(8, 48)
        self.editor_font_size.setValue(12)
        self.editor_font_size.setSuffix(" pt")
        editor_font_layout.addWidget(self.editor_font_size)
        editor_font_layout.addStretch()
        font_layout.addLayout(editor_font_layout)
        cont_layout.addWidget(font_group)
        cont_layout.addStretch()

        scroll.setWidget(container)
        self.tab_widget.addTab(tab, "Appearance")
    
    def create_editor_tab(self):
        """Create the editor settings tab."""
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(15)
        
        # Text editing group
        editing_group = QGroupBox("Text Editing")
        editing_layout = QVBoxLayout(editing_group)
        
        # Word wrap (the note editor and the project notes in Project Details)
        self.word_wrap_check = QCheckBox("Wrap long lines in notes")
        self.word_wrap_check.setChecked(True)
        editing_layout.addWidget(self.word_wrap_check)

        # Show line numbers
        self.line_numbers_check = QCheckBox("Show line numbers in the note editor")
        self.line_numbers_check.setChecked(False)
        editing_layout.addWidget(self.line_numbers_check)
        
        # Tab size
        tab_size_layout = QHBoxLayout()
        tab_size_layout.addWidget(QLabel("Tab size:"))
        self.tab_size_spin = IntegerInput()
        self.tab_size_spin.setRange(2, 8)
        self.tab_size_spin.setValue(4)
        self.tab_size_spin.setSuffix(" spaces")
        tab_size_layout.addWidget(self.tab_size_spin)
        tab_size_layout.addStretch()
        editing_layout.addLayout(tab_size_layout)
        
        layout.addWidget(editing_group)
        layout.addStretch()
        self.tab_widget.addTab(tab, "Editor")
    
    def create_buttons(self, layout):
        """Create the button frame."""
        # Imported lazily to avoid a circular import: this module is imported
        # by pandaplot.gui.dialogs.__init__, and pandaplot.gui.components.common.p_button
        # sits under the pandaplot.gui.components package, whose __init__ imports
        # CollapsibleSidebar, which in turn imports SettingsDialog from this module.
        from pandaplot.gui.components.common.p_button import PButton

        self.button_frame = QFrame()
        button_layout = QHBoxLayout(self.button_frame)
        button_layout.setContentsMargins(16, 12, 16, 12)
        
        # Reset button
        self.reset_btn = PButton(
            "Reset to Defaults", role="secondary", on_click=self.reset_to_defaults
        )
        button_layout.addWidget(self.reset_btn)

        button_layout.addStretch()

        # Cancel button
        self.cancel_btn = PButton("Cancel", role="secondary", on_click=self.reject)
        button_layout.addWidget(self.cancel_btn)

        # Apply button
        self.apply_btn = PButton("Apply", role="primary", on_click=self.apply_settings)
        button_layout.addWidget(self.apply_btn)

        # OK button
        self.ok_btn = PButton("OK", role="primary", on_click=self.accept_settings)
        self.ok_btn.setDefault(True)
        button_layout.addWidget(self.ok_btn)
        
        layout.addWidget(self.button_frame)
    
    def load_current_settings(self, *, force: bool = False):
        """Load current settings from the configuration manager (or defaults).

        `force=True` (used by reset_to_defaults()) always rebuilds
        original_settings/current_settings and resyncs the UI, even if the
        freshly-loaded config equals what was already loaded -- Reset must
        resync visible widgets regardless of whether the persisted config
        actually changed (e.g. it was already at defaults, so the
        underlying command was a no-op).

        Without `force`, an unchanged reload (e.g. triggered by an
        unrelated CONFIG_UPDATED event while the dialog is open) returns
        immediately without touching either settings dict -- current_settings
        can hold state that lives nowhere else (accent_color, set directly by
        choose_accent_color() with no backing widget for
        get_current_settings_from_ui() to read back from), so overwriting it
        on a no-op reload would silently discard a pending, not-yet-applied
        pick.
        """
        cfg: ApplicationConfig | None = None
        if self._config_manager is not None:
            cfg = self._config_manager.config
        if cfg is None:
            cfg = ApplicationConfig.default()

        display_cfg = getattr(cfg, "chart_display", None)
        unit = getattr(display_cfg, "measurement_unit", LengthUnit.CM)
        if not isinstance(unit, LengthUnit):
            unit = LengthUnit.CM
        raw_width = getattr(display_cfg, "default_width_cm", 20)
        raw_height = getattr(display_cfg, "default_height_cm", 15)

        new_settings = {
            "auto_save": cfg.auto_save.enabled,
            "auto_save_interval": cfg.auto_save.interval_seconds,
            "theme": THEME_DISPLAY.get(cfg.appearance.theme.value, "Auto (System)"),
            "accent_color": cfg.appearance.accent_color,
            "interface_font_size": cfg.appearance.interface_font_size,
            "editor_font_size": cfg.appearance.editor_font_size,
            "word_wrap": cfg.editor.word_wrap,
            "line_numbers": cfg.editor.line_numbers,
            "tab_size": cfg.editor.tab_size,
            "chart_dpi": getattr(display_cfg, "dpi", 100),
            "chart_width": quantize_cm(raw_width, unit),
            "chart_height": quantize_cm(raw_height, unit),
            "measurement_unit": unit.value,
        }
        if not force and getattr(self, "original_settings", None) == new_settings:
            return

        self._chart_width_raw_cm = raw_width
        self._chart_height_raw_cm = raw_height
        self.original_settings = new_settings
        self.current_settings = self.original_settings.copy()
        self.apply_settings_to_ui()

    def setup_event_subscriptions(self):
        """Subscribe to config update events to reflect external changes while dialog open."""
        # CONFIG_RESET and CONFIG_LOADED need no subscription of their own:
        # EventHierarchy delivers them to CONFIG_UPDATED subscribers too.
        self.subscribe_to_event(ConfigEvents.CONFIG_UPDATED, self._on_config_event)
    
    def _on_config_event(self, data: dict[str, Any]):
        if self._applying:
            return
        config = data.get("config")
        if not config:
            return
        # Re-load from live config
        self.load_current_settings()

    def apply_settings_to_ui(self):
        """Apply current settings to UI controls."""
        self.auto_save_check.setChecked(self.current_settings["auto_save"])
        self.auto_save_interval.setValue(self.current_settings["auto_save_interval"])
        self.theme_combo.setCurrentText(self.current_settings["theme"])
        self.interface_font_size.setValue(self.current_settings["interface_font_size"])
        self.editor_font_size.setValue(self.current_settings["editor_font_size"])
        self.word_wrap_check.setChecked(self.current_settings["word_wrap"])
        self.line_numbers_check.setChecked(self.current_settings["line_numbers"])
        self.tab_size_spin.setValue(self.current_settings["tab_size"])
        if "chart_dpi" in self.current_settings:
            self.chart_dpi_spin.setValue(self.current_settings["chart_dpi"])
        if "measurement_unit" in self.current_settings:
            unit_value = self.current_settings["measurement_unit"]
            self.chart_unit_combo.blockSignals(True)  # noqa: FBT003 - Qt method, no keyword args
            self.chart_unit_combo.setCurrentText(UNIT_DISPLAY.get(unit_value, UNIT_DISPLAY["cm"]))
            self.chart_unit_combo.blockSignals(False)  # noqa: FBT003 - Qt method, no keyword args
            self._apply_chart_size_unit(unit_value)
        if "chart_width" in self.current_settings:
            self.chart_width_spin.setValue(from_cm(self.current_settings["chart_width"], self._chart_size_unit))
        if "chart_height" in self.current_settings:
            self.chart_height_spin.setValue(from_cm(self.current_settings["chart_height"], self._chart_size_unit))

        # Update accent color button
        color = self.current_settings["accent_color"]
        self.accent_color_btn.setStyleSheet(f"background-color: {color}; border-radius: 4px;")
    
    def get_current_settings_from_ui(self) -> dict[str, Any]:
        """Get current settings from UI controls."""
        return {
            "auto_save": self.auto_save_check.isChecked(),
            "auto_save_interval": self.auto_save_interval.value(),
            "theme": self.theme_combo.currentText(),
            "accent_color": self.current_settings["accent_color"],  # Updated via color picker
            "interface_font_size": self.interface_font_size.value(),
            "editor_font_size": self.editor_font_size.value(),
            "word_wrap": self.word_wrap_check.isChecked(),
            "line_numbers": self.line_numbers_check.isChecked(),
            "tab_size": self.tab_size_spin.value(),
            "chart_dpi": self.chart_dpi_spin.value(),
            "chart_width": to_cm(self.chart_width_spin.value(), self._chart_size_unit),
            "chart_height": to_cm(self.chart_height_spin.value(), self._chart_size_unit),
            "measurement_unit": UNIT_REVERSE.get(self.chart_unit_combo.currentText(), "cm"),
        }
    
    def choose_accent_color(self):
        """Open color picker for accent color."""
        current_color = QColor(self.current_settings["accent_color"])
        color = QColorDialog.getColor(current_color, self, "Choose Accent Color")
        
        if color.isValid():
            color_str = color.name()
            self.current_settings["accent_color"] = color_str
            self.accent_color_btn.setStyleSheet(f"background-color: {color_str}; border-radius: 4px;")
    
    def reset_to_defaults(self):
        """Reset all settings to defaults."""
        reply = QMessageBox.question(
            self,
            "Reset Settings",
            "Are you sure you want to reset all settings to their default values?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No
        )
        
        if reply == QMessageBox.StandardButton.Yes:
            if self._config_manager:
                # Route through the same undoable command Apply/OK use,
                # instead of ConfigManager.reset() directly, so "Reset to
                # Defaults" is itself undoable and doesn't strand a
                # then-unrecoverable pre-reset state. Only the sections
                # reset_defaults() actually touches -- recent_projects and
                # session/window state are deliberately left alone by both.
                defaults = ApplicationConfig.default().to_dict()
                mapping = {
                    section: defaults[section]
                    for section in ("auto_save", "appearance", "editor", "chart_display")
                }
                # execute_command()'s bool return can't distinguish "already
                # at defaults" (NOOP) from a real save failure -- check
                # against the current config first, the same way
                # ChangeSettingsCommand itself would, so a genuine failure
                # gets the same warning Apply shows instead of silently
                # reloading the (unreset) old values.
                current = ChangeSettingsCommand._extract_matching(
                    self._config_manager.as_dict(), mapping
                )
                if current != mapping:
                    success = self.app_context.get_command_executor().execute_command(
                        ChangeSettingsCommand(
                            self.app_context, mapping, config_manager=self._config_manager
                        )
                    )
                    if not success:
                        QMessageBox.warning(
                            self,
                            "Settings Not Saved",
                            "Your settings could not be reset. Please try again.",
                        )
                        return
            self.load_current_settings(force=True)
    
    def apply_settings(self) -> bool:
        """Apply settings without closing the dialog.

        Returns True when it's safe for a caller to close the dialog
        afterwards -- either nothing needed applying, or the apply
        succeeded. Returns False only when the underlying command actually
        failed, so accept_settings() (the OK button) can keep the dialog
        open instead of silently discarding the failed edit.
        """
        new_ui_settings = self.get_current_settings_from_ui()
        if new_ui_settings == self.original_settings:
            return True

        self.current_settings = new_ui_settings
        self._applying = True
        try:
            if self._config_manager:
                # get_current_settings_from_ui() derives chart_width/height by
                # converting the spin boxes' displayed (unit-rounded) value
                # back to cm -- lossy for units like inches. When the user
                # never actually touched the size fields, that round trip
                # would otherwise silently degrade the stored centimeter
                # defaults on every Apply. Detect "unchanged" by comparing at
                # the display unit's own precision, and persist the exact
                # last-known cm value in that case.
                width_cm = self.current_settings.get("chart_width", 20)
                height_cm = self.current_settings.get("chart_height", 15)
                if quantize_cm(width_cm, self._chart_size_unit) == quantize_cm(
                        self._chart_width_raw_cm, self._chart_size_unit):
                    width_cm = self._chart_width_raw_cm
                if quantize_cm(height_cm, self._chart_size_unit) == quantize_cm(
                        self._chart_height_raw_cm, self._chart_size_unit):
                    height_cm = self._chart_height_raw_cm

                # Build mapping for config update
                mapping = {
                    "auto_save": {
                        "enabled": self.current_settings["auto_save"],
                        "interval_seconds": self.current_settings["auto_save_interval"],
                    },
                    "appearance": {
                        "theme": THEME_REVERSE.get(self.current_settings["theme"], "system"),
                        "accent_color": self.current_settings["accent_color"],
                        "interface_font_size": self.current_settings["interface_font_size"],
                        "editor_font_size": self.current_settings["editor_font_size"],
                    },
                    "editor": {
                        "word_wrap": self.current_settings["word_wrap"],
                        "line_numbers": self.current_settings["line_numbers"],
                        "tab_size": self.current_settings["tab_size"],
                    },
                    "chart_display": {
                        "dpi": self.current_settings.get("chart_dpi", 100),
                        "default_width_cm": width_cm,
                        "default_height_cm": height_cm,
                        "measurement_unit": self.current_settings.get("measurement_unit", "cm"),
                    }
                }
                success = self.app_context.get_command_executor().execute_command(
                    ChangeSettingsCommand(
                        self.app_context, mapping, config_manager=self._config_manager
                    )
                )
                if not success:
                    # A failed/no-op config write must not be reported as an
                    # applied change -- otherwise original_settings advances
                    # to values that were never actually persisted, and a
                    # later Apply with the same values is wrongly skipped by
                    # the guard above.
                    QMessageBox.warning(
                        self,
                        "Settings Not Saved",
                        "Your settings could not be saved. Please try again.",
                    )
                    return False
                self._chart_width_raw_cm = width_cm
                self._chart_height_raw_cm = height_cm
            self.original_settings = self.current_settings.copy()
            self.settings_changed.emit(self.current_settings)
            return True
        finally:
            self._applying = False

    def accept_settings(self):
        """Apply settings and close the dialog, unless applying failed --
        a failed apply must not silently close the dialog and discard the
        edit with no indication anything went wrong."""
        if self.apply_settings():
            self.accept()
    
    def reject(self):
        """Cancel and close the dialog without applying changes."""
        # Check if settings have changed
        current_ui_settings = self.get_current_settings_from_ui()
        
        if current_ui_settings != self.original_settings:
            reply = QMessageBox.question(
                self,
                "Unsaved Changes",
                "You have unsaved changes. Are you sure you want to close without saving?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No
            )
            
            if reply == QMessageBox.StandardButton.No:
                return
        
        super().reject()
    
    @staticmethod
    def show_settings_dialog(app_context, parent=None):
        """Convenient static method to show the settings dialog."""
        dialog = SettingsDialog(app_context, parent)
        return dialog.exec()
