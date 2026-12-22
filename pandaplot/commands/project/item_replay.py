"""Helpers for commands that put the items they created back on redo().

A command keeps the objects it created, so redo() adds them back under the same
ids instead of building new ones. undo() takes the object to keep from the
project (`latest`), because DeleteItemCommand.undo() swaps in a rebuilt copy and
the edits made to that copy are what later undo() calls reverted.
"""

from collections.abc import Sequence

from pandaplot.models.project.items import Item
from pandaplot.models.project.project import Project


def latest[T: Item](project: Project, retained: T) -> T:
    """Return the object the project now holds for `retained`, or `retained` itself if it has none."""
    live = project.find_item(retained.id)
    return live if isinstance(live, type(retained)) else retained


def add_items(project: Project, items: Sequence[Item], parent_id: str | None) -> None:
    """Add `items` under `parent_id` in order, all or nothing.

    Raises:
        Exception: Whatever Project.add_item() raised, after the items already added were removed again.
    """
    added: list[Item] = []
    try:
        for item in items:
            project.add_item(item, parent_id=parent_id)
            added.append(item)
    except Exception:
        for item in reversed(added):
            project.remove_item(item)
        raise
