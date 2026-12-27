"""Tests for ProjectPanelCommandManager.open_selected_item."""
from unittest.mock import Mock

from pandaplot.gui.components.sidebar.project.project_command_manager import (
    ProjectPanelCommandManager,
)
from pandaplot.models.events.event_types import UIEvents
from pandaplot.models.project.items import ImageGallery


def test_opening_an_empty_gallery_requests_a_tab_with_its_name():
    """An empty gallery has len() 0, but it is still the selected item (#539)."""
    gallery = ImageGallery(name="Trip")
    selected_row = Mock()
    selected_row.data.return_value = {"type": "imagegallery", "id": gallery.id, "data": gallery}
    manager = ProjectPanelCommandManager.__new__(ProjectPanelCommandManager)
    manager.app_state = Mock()
    manager.get_current_item = Mock(return_value=selected_row)

    manager.open_selected_item()

    manager.app_state.event_bus.emit.assert_called_once()
    event, payload = manager.app_state.event_bus.emit.call_args.args
    assert event == UIEvents.TAB_OPEN_REQUESTED
    assert payload["item_id"] == gallery.id
    assert payload["item_name"] == "Trip"
