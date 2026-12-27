"""Add or remove several project items as one step, for commands that create more than one item."""

from collections.abc import Sequence

from pandaplot.commands.base_command import CommandStateCorruptedError
from pandaplot.models.project import Project
from pandaplot.models.project.items import Item, ItemCollection


def _collection(project: Project, parent_id: str | None) -> Item | None:
    return project.find_item(parent_id) if parent_id is not None else project.root


def add_items(project: Project, items: Sequence[Item], parent_id: str | None) -> None:
    """Add `items` under `parent_id` in order, or none of them.

    Raises:
        CommandStateCorruptedError: If adding one failed and the ones before it could not be removed again.
        Exception: Whatever Project.add_item() raised, after the project was put back as it was.
    """
    parent = _collection(project, parent_id)
    modified_at = parent.modified_at if parent is not None else ""
    added: list[Item] = []
    try:
        for item in items:
            project.add_item(item, parent_id=parent_id)
            added.append(item)
    except Exception:
        try:
            for item in reversed(added):
                project.remove_item(item)
        except Exception as rollback_error:
            raise CommandStateCorruptedError("Items that were already added could not be removed again") from rollback_error
        if parent is not None:
            parent.modified_at = modified_at
        raise


def remove_items(project: Project, items: Sequence[Item]) -> None:
    """Remove all of `items`, or none of them. They must not be collections.

    Raises:
        CommandStateCorruptedError: If removing one failed and the ones before it could not be put back.
        Exception: Whatever Project.remove_item() raised, after the project was put back as it was.
    """
    # The collection, position and collection's modification time before each removal.
    removed: list[tuple[Item, Item | None, int | None, str]] = []
    try:
        for item in items:
            parent = _collection(project, item.parent_id)
            index = list(parent.items).index(item.id) if isinstance(parent, ItemCollection) else None
            modified_at = parent.modified_at if parent is not None else ""
            project.remove_item(item)
            removed.append((item, parent, index, modified_at))
    except Exception:
        try:
            for item, parent, index, modified_at in reversed(removed):
                project.add_item(item, parent_id=parent.id if parent is not None else None, index=index)
                if parent is not None:
                    parent.modified_at = modified_at
        except Exception as rollback_error:
            raise CommandStateCorruptedError("Items that were already removed could not be put back") from rollback_error
        raise
