"""Helpers shared by the sketch commands."""
import logging
from typing import Protocol

from pandaplot.commands.project.current_project import get_current_project
from pandaplot.models.events import SketchEvents
from pandaplot.models.events.event_data import SketchChangedData
from pandaplot.models.project.items.sketch import Sketch
from pandaplot.models.state import AppContext


class SketchCommand(Protocol):
    """A command that changed one sketch and kept it as ``sketch``."""

    app_context: AppContext
    sketch: Sketch
    logger: logging.Logger


def rebind_live_sketch(command: SketchCommand, action: str) -> bool:
    """Point ``command.sketch`` at the live sketch with the same id before an undo or redo.

    Deleting a sketch and undoing the delete puts a copy in the project, so the object
    the command changed in execute() may be detached, and edits to it would never be seen.

    Args:
        command: The command about to undo or redo.
        action: What is being attempted, such as ``"RenameSketchLayerCommand.undo"``, for the warning.

    Returns:
        False, with a warning logged, if the sketch is not in the current project. The caller then
        returns ``CommandResult.ABORTED`` without changing anything.
    """
    project = get_current_project(command.app_context)
    item = project.find_item(command.sketch.id) if project is not None else None
    if not isinstance(item, Sketch):
        command.logger.warning("%s: sketch '%s' no longer exists; nothing changed", action, command.sketch.id)
        return False
    command.sketch = item
    return True


def emit_sketch_changed(app_context: AppContext, sketch: Sketch) -> None:
    """Announce that `sketch`'s layers or elements changed."""
    app_context.event_bus.emit(SketchEvents.SKETCH_CHANGED, SketchChangedData(sketch_id=sketch.id).to_dict())


def locked_element_ids(sketch: Sketch, element_ids: list[str]) -> list[str]:
    """The ids in `element_ids` whose element sits on a locked layer."""
    locked = []
    for element_id in element_ids:
        found = sketch.find_element(element_id)
        if found is not None and found[0].locked:
            locked.append(element_id)
    return locked
