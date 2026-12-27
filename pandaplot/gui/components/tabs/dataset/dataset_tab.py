from collections.abc import Iterable
from typing import override

from PySide6.QtCore import QModelIndex
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QVBoxLayout,
    QWidget,
)

from pandaplot.gui.components.common.empty_state_panel import EmptyStatePanel
from pandaplot.gui.components.common.p_button import PButton
from pandaplot.gui.components.tabs.dataset.dataset_table_view import DatasetTableView
from pandaplot.gui.components.tabs.dataset.pandas_table_model import PandasTableModel
from pandaplot.gui.core.widget_extension import PWidget
from pandaplot.models.events import DatasetOperationEvents
from pandaplot.models.events.event_data import DatasetColumnsAddedData
from pandaplot.models.events.event_types import DatasetEvents, ProjectEvents
from pandaplot.models.project.items.dataset import Dataset
from pandaplot.models.state.app_context import AppContext
from pandaplot.services.theme.theme_manager import ThemeManager


class DatasetTab(PWidget):
    """
    Tab widget for displaying dataset contents in an editable table format.
    """

    def __init__(self, app_context: AppContext, dataset: Dataset, parent: QWidget):
        super().__init__(app_context=app_context, parent=parent)
        self.dataset = dataset
        
        # Initialize the pandas table model and view
        self.table_model = PandasTableModel(app_context, dataset, self)
        self.table_view = DatasetTableView(app_context, self.table_model, self)
        
        self.logger.debug("Initializing DatasetTab for dataset: %s (ID: %s)",
                          dataset.name, dataset.id)

        self._initialize()
        self.load_dataset_data()
        self._update_empty_state()

    def setup_event_subscriptions(self):
        """Set up event subscriptions for dataset updates."""
        # Subscribe to dataset operation events
        self.subscribe_to_event(
            DatasetOperationEvents.DATASET_COLUMN_ADDED, self.on_dataset_column_added)
        self.subscribe_to_event(
            DatasetOperationEvents.DATASET_ROW_ADDED, self.on_dataset_row_added)
        self.subscribe_to_event(
            DatasetOperationEvents.DATASET_BULK_UPDATE, self.on_dataset_bulk_update)
        self.subscribe_to_event(
            ProjectEvents.PROJECT_ITEM_RENAMED, self.on_dataset_renamed)
        # DATASET_CHANGED is the parent of every row, column, data, bulk and import event (including undo's
        # re-emitted events), so one subscription keeps the empty state current.
        self.subscribe_to_event(
            DatasetEvents.DATASET_CHANGED, self.on_dataset_changed)

    def on_dataset_changed(self, event_data: dict) -> None:
        """Re-check the empty state when this dataset changes."""
        if event_data.get("dataset_id") == self.dataset.id:
            self._update_empty_state()

    def _update_empty_state(self) -> None:
        """Show the empty-state panel above the table when the dataset has no columns or no rows."""
        df = self.dataset.data
        if df is None or df.shape[1] == 0:
            self.empty_state_panel.set_heading("This dataset has no columns")
        elif df.shape[0] == 0:
            self.empty_state_panel.set_heading("This dataset has no rows")
        else:
            self.empty_state_panel.setVisible(False)
            return
        self.empty_state_panel.setVisible(True)

    def _add_rows_columns(self) -> None:
        """Open the Add Rows / Columns command for this dataset."""
        from pandaplot.commands.project.dataset import AddRowsColumnsCommand

        self.app_context.get_command_executor().execute_command(
            AddRowsColumnsCommand(self.app_context, dataset_id=self.dataset.id))

    def on_dataset_renamed(self, event_data: dict):
        """Update the tab title when the underlying dataset item is renamed."""
        if event_data.get("item_id") == self.dataset.id:
            self.refresh_tab_title()

    def refresh_tab_title(self):
        """Push the current tab title up to the tab container."""
        parent_container = self.parent()
        while parent_container is not None and not hasattr(parent_container, "update_tab_title"):
            parent_container = parent_container.parent()
        if parent_container:
            update_fn = getattr(parent_container, "update_tab_title", None)
            if callable(update_fn):
                try:
                    update_fn(self, self.get_tab_title())
                except Exception:
                    self.logger.debug("Failed to update tab title on parent container", exc_info=True)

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
        accent = palette.get("accent", "#4A90E2")

        self.empty_state_panel.set_tokens(theme_manager.get_design_tokens())

        # Apply styling to table view
        self.table_view.setStyleSheet(f"""
            QTableView {{
                background-color: {card_bg};
                border: 1px solid {card_border};
                selection-background-color: {card_hover};
                gridline-color: {card_border};
                color: {base_fg};
            }}
            QTableView::item {{
                padding: 5px;
                border-bottom: 1px solid {card_border};
            }}
            QTableView::item:selected {{
                background-color: {card_hover};
                color: {accent};
            }}
            QTableView::item:focus {{
                border: 2px solid {accent};
                background-color: {card_hover};
            }}
            QHeaderView::section {{
                background-color: {card_hover};
                padding: 8px;
                border: 1px solid {card_border};
                font-weight: bold;
                color: {base_fg};
            }}
        """)

    def on_dataset_column_added(self, event_data):
        """Handle when a column is added to any dataset."""
        self.logger.debug(
            "DatasetTab received DATASET_COLUMN_ADDED event: %s", event_data)
        dataset_id = event_data.get("dataset_id")
        self.logger.debug("Event dataset_id: %s, current dataset_id: %s",
                          dataset_id, self.dataset.id if self.dataset else "None")
        if dataset_id == self.dataset.id:
            self.logger.info(
                "Column added event received for dataset %s", dataset_id)
            positions = DatasetColumnsAddedData.from_dict(event_data).column_positions
            # The table model announces this whole range as inserted, so all of it needs a width.
            # The other columns keep theirs, including widths the user set by hand.
            self._auto_resize_columns(range(min(positions), max(positions) + 1))
        else:
            self.logger.debug(
                "Dataset IDs don't match, ignoring DATASET_COLUMN_ADDED event for dataset %s", dataset_id)

    def on_dataset_row_added(self, event_data):
        """Handle when a row is added to any dataset."""
        dataset_id = event_data.get("dataset_id")
        if dataset_id == self.dataset.id:
            self.logger.info(
                "Row added event received for dataset %s", dataset_id)
            self.load_dataset_data()  # Refresh the table to show new row

    def on_dataset_bulk_update(self, event_data):
        """Handle bulk updates to any dataset."""
        dataset_id = event_data.get("dataset_id")
        if dataset_id == self.dataset.id:
            self.logger.info(
                "Bulk update event received for dataset %s", dataset_id)
            self.load_dataset_data()  # Refresh the table

    @override
    def _init_ui(self):
        """Initialize the UI layout and components."""
        # Main layout
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(10, 10, 10, 10)
        main_layout.setSpacing(10)

        self.empty_state_panel = EmptyStatePanel(
            self.app_context,
            heading="This dataset has no rows",
            description="Add rows and columns, then type or paste values.",
            icon_name="table",
            actions=[("Add Rows / Columns...", self._add_rows_columns)],
            parent=self,
        )
        self.empty_state_panel.setVisible(False)
        main_layout.addWidget(self.empty_state_panel)

        # Add the table view directly - no edit mode toggle needed
        main_layout.addWidget(self.table_view)

        # Actions section
        self.create_actions_section(main_layout)

    def create_actions_section(self, layout):
        """Create action buttons section."""
        actions_frame = QFrame()
        actions_layout = QHBoxLayout(actions_frame)
        actions_layout.setContentsMargins(0, 5, 0, 0)

        # Create chart button
        self.create_chart_btn = PButton(
            "Create Chart", role="primary", on_click=self.create_chart_from_data
        )
        actions_layout.addWidget(self.create_chart_btn)

        self.analyze_measurements_btn = PButton(
            "Analyze Measurements",
            role="secondary",
            on_click=self.analyze_measurements,
        )
        actions_layout.addWidget(self.analyze_measurements_btn)

        # Export data button
        self.export_btn = PButton("Export Data", role="secondary", on_click=self.export_data)
        actions_layout.addWidget(self.export_btn)

        # Add stretch to push buttons to the left
        actions_layout.addStretch()

        layout.addWidget(actions_frame)

    def _on_editing_started(self, index: "QModelIndex"):
        """Handle when cell editing starts."""
        self.logger.debug("Editing started at row %d, col %d", index.row(), index.column())

    def _on_editing_finished(self, index: "QModelIndex"):
        """Handle when cell editing finishes."""
        self.logger.debug("Editing finished at row %d, col %d", index.row(), index.column())

    def load_dataset_data(self):
        """Load and display the dataset data in the table view."""
        self.logger.debug("Loading dataset data for: %s",
                          self.dataset.name if self.dataset else "None")
        
        # The PandasTableModel automatically handles data loading when dataset is set
        # Log the data shape for debugging
        df = self.dataset.data
        if df is not None:
            rows, cols = df.shape
            self.logger.info("Successfully loaded dataset '%s' with %d rows and %d columns",
                             self.dataset.name, rows, cols)
            
            # Auto-resize columns to fit content optimally
            self._auto_resize_columns()
        else:
            self.logger.info("Dataset '%s' has no data to display", self.dataset.name)

    def _auto_resize_columns(self, columns: Iterable[int] | None = None) -> None:
        """Fit column widths to the header and the first rows from the top visible one, within limits.

        Args:
            columns: Positions of the columns to resize, or None for all of them.
        """
        if not self.table_view or not self.dataset or self.dataset.data is None:
            return

        min_width = 100  # Keeps short headers readable (especially with two-line headers)
        max_width = 300  # Prevents extremely wide columns

        header = self.table_view.horizontalHeader()
        for column in range(self.table_view.model().columnCount()) if columns is None else columns:
            self.table_view.resizeColumnToContents(column)
            header.resizeSection(column, max(min_width, min(header.sectionSize(column), max_width)))

        self.logger.debug("Auto-resized columns for dataset '%s'", self.dataset.name)

    def get_tab_title(self) -> str:
        """Get the title for this tab."""
        return self.dataset.name

    def get_tab_data(self) -> dict:
        """Identify this tab to TabContainer for session/event bookkeeping."""
        return {"type": "dataset", "id": self.dataset.id}

    def create_chart_from_data(self):
        """Create a chart from this dataset, pre-selecting any columns the
        user has already selected in this tab's table view."""
        if not self.app_context:
            return

        self.logger.info(
            "Requesting chart creation from dataset %s", self.dataset.id)

        parent_widget = self.parent()
        while parent_widget and not hasattr(parent_widget, "create_chart_from_dataset"):
            parent_widget = parent_widget.parent()

        if parent_widget and hasattr(parent_widget, "create_chart_from_dataset"):
            try:
                create_method = getattr(
                    parent_widget, "create_chart_from_dataset", None)
                if callable(create_method):
                    create_method(
                        self.dataset.id,
                        preselected_column_ids=self._selected_column_ids(),
                    )
                else:
                    self.logger.warning(
                        "create_chart_from_dataset not callable on parent for dataset %s", self.dataset.id)
            except Exception:
                self.logger.exception("Error creating chart from dataset %s", self.dataset.id)
        else:
            self.logger.warning(
                "Could not find tab container to create chart for dataset %s", self.dataset.id)

    def _selected_column_ids(self) -> list[str]:
        """Column ids currently selected in this tab's table view, in column order."""
        return self.table_view.get_selected_column_ids()

    def analyze_measurements(self) -> None:
        """Open the measurement-analysis wizard for this dataset."""
        parent_widget = self.parent()
        while parent_widget is not None and not hasattr(parent_widget, "analyze_measurements_for_dataset"):
            parent_widget = parent_widget.parent()

        if parent_widget is None:
            self.logger.warning(
                "Could not find tab container to analyze dataset %s",
                self.dataset.id,
            )
            return

        analyze_method = getattr(parent_widget, "analyze_measurements_for_dataset", None)
        if not callable(analyze_method):
            self.logger.warning(
                "analyze_measurements_for_dataset not callable on parent for dataset %s",
                self.dataset.id,
            )
            return

        analyze_method(self.dataset.id, parent_widget=self)

    def export_data(self):
        """Export the dataset to a file."""
        if not self.app_context or not self.dataset:
            return
            
        from pandaplot.commands.project.dataset.export_dataset_command import ExportDatasetCommand
        
        self.logger.info(
            "Export data requested for dataset %s", self.dataset.id
        )
        
        # Set the parent widget in UIController for proper dialog centering
        self.app_context.get_ui_controller().set_parent_widget(self)
        
        # Execute the export command
        export_command = ExportDatasetCommand(
            self.app_context, 
            self.dataset.id
        )
        
        # ExportDatasetCommand.occupies_undo_slot() returns False, so this
        # never lands on the undo stack -- but routing it through the
        # executor keeps logging/exception handling consistent with other
        # commands.
        self.app_context.get_command_executor().execute_command(export_command)