from copy import deepcopy
from typing import Any, override

from pandaplot.commands.base_command import Command, CommandResult, CommandStateCorruptedError
from pandaplot.commands.project.current_project import get_current_project
from pandaplot.gui.controllers.ui_controller import UIController
from pandaplot.models.events.event_types import ProjectEvents
from pandaplot.models.project.items import Item, ItemCollection
from pandaplot.models.state import AppContext, AppState


class DeleteItemCommand(Command):
    """
    Generic command to delete a project item, retaining a detached snapshot of it (and any subtree) for undo.
    This command works with any item type that extends the Item base class.

    Also cascades to any item that references something being deleted (directly,
    or as part of deleting a Folder that contains it) via Item.on_items_removed --
    e.g. a Chart's data_series referencing a Dataset. This command has no
    knowledge of which item types have dependencies or what those dependencies
    look like; that lives entirely on the dependent item's own class.
    """

    def __init__(self, app_context: AppContext, item_id: str, *, confirm: bool = True):
        super().__init__()
        self.app_context = app_context
        self.app_state: AppState = app_context.get_app_state()
        self.ui_controller: UIController = app_context.get_ui_controller()

        self.item_id = item_id
        self.confirm = confirm

        # Store state for undo
        self.deleted_item_data: dict[str, Any] | None = None
        self.deleted_item_class: type[Item] | None = None
        self._deleted_snapshot: Item | None = None
        self.parent_item: Item | None = None
        self._deleted_index: int | None = None
        self._parent_modified_at: str | None = None

        # Items whose on_items_removed() hook fired because they referenced
        # something being deleted, keyed by item id -- captured fresh in
        # execute()/redo() (via _apply_dependency_cleanup) so undo() can
        # restore each one to its exact prior state.
        self._snapshots: dict[str, Any] = {}

    def _collect_ids_under(self, item: Item) -> set:
        """item.id plus, recursively, every child id if item is a Folder --
        project.remove_item() cascades to children the same way."""
        ids = {item.id}
        if isinstance(item, ItemCollection):
            for child in item.get_items():
                ids |= self._collect_ids_under(child)
        return ids

    def _apply_dependency_cleanup(self, project, removed_ids: set, before: list[tuple[Item, dict[str, Any]]]) -> None:
        """Call on_items_removed() on every item that references something in
        `removed_ids`, snapshotting each one that was actually affected so
        undo() can restore it exactly. Recomputes from scratch every call, so
        it's safe to call again from redo() after undo() has put those
        references back.

        Each item's state is appended to `before` ahead of its hook, so the
        caller can reverse the cascade if a hook raises partway through."""
        self._snapshots = {}
        dependency_classes = tuple(Item._dependency_aware_classes)
        for other in project.get_all_items() if dependency_classes else ():
            if other.id in removed_ids or not isinstance(other, dependency_classes):
                continue
            if not removed_ids & (other.referenced_item_ids() or set()):
                continue
            before.append((other, deepcopy(vars(other))))
            snapshot = other.on_items_removed(removed_ids)
            if snapshot is not None:
                self._snapshots[other.id] = snapshot
                self._emit_dependency_update_event(other)

    def _restore_dependency_cleanup(self, project, before: list[tuple[Item, dict[str, Any]]]) -> None:
        """Undo _apply_dependency_cleanup: restore every affected item to
        what it was right before this command's execute()/redo() ran.
        `before` is filled as in _apply_dependency_cleanup()."""
        for item_id, snapshot in self._snapshots.items():
            item = project.find_item(item_id)
            if item is not None:
                before.append((item, deepcopy(vars(item))))
                item.restore_removed_items_snapshot(snapshot)
                self._emit_dependency_update_event(item)

    def _put_dependents_back(self, before: list[tuple[Item, dict[str, Any]]]) -> None:
        """Reset each dependent to its state in `before`. This doesn't use the
        items' own hooks because a hook that raised may have left its item half
        changed, without a snapshot to restore."""
        for item, state in before:
            vars(item).clear()
            vars(item).update(state)
        for item, _ in before:
            self._emit_dependency_update_event(item)

    def _parent_collection(self, project, item: Item) -> Item:
        """The collection that holds `item`; the project root for a top-level item."""
        parent = project.find_item(item.parent_id) if item.parent_id else None
        return parent if parent is not None else project.root

    def _sibling_index(self, project, item: Item) -> int | None:
        """Position of `item` among its siblings, so undo() can put it back."""
        parent = self._parent_collection(project, item)
        if not isinstance(parent, ItemCollection):
            return None
        keys = list(parent.items.keys())
        return keys.index(item.id) if item.id in keys else None

    def _subtree_intact(self, project, item: Item, subtree_ids: set) -> bool:
        """True if `item` is still attached and every id in its subtree is
        still indexed, i.e. a failed removal changed nothing."""
        return project.find_item(item.id) is item and all(project.find_item(i) is not None for i in subtree_ids)

    def _remove_with_rollback(self, project, item: Item) -> None:
        """Strip the references to `item` and its subtree from their
        dependents, then remove `item`. If either step raises, put the
        dependents back and re-raise.

        Raises:
            CommandStateCorruptedError: If the dependents could not be put
                back, or only part of the subtree was removed.
        """
        subtree_ids = self._collect_ids_under(item)
        before: list[tuple[Item, dict[str, Any]]] = []
        try:
            self._apply_dependency_cleanup(project, subtree_ids, before)
            project.remove_item(item)
        except Exception as remove_error:
            self._snapshots = {}
            try:
                self._put_dependents_back(before)
            except Exception as restore_error:
                raise CommandStateCorruptedError(f"Items referencing '{item.id}' could not be restored") from restore_error
            if not self._subtree_intact(project, item, subtree_ids):
                raise CommandStateCorruptedError(f"Item '{item.id}' was only partly removed") from remove_error
            raise

    def _restore_with_rollback(self, project, item: Item) -> None:
        """Add the deleted `item` back and relink its dependents. If either
        step raises, take `item` out again and unlink them, then re-raise.

        Raises:
            CommandStateCorruptedError: If that could not be reversed.
        """
        parent_id = self.parent_item.id if self.parent_item is not None else None
        parent = project.find_item(parent_id) if parent_id is not None else None
        if parent is None:
            parent = project.root
        parent_modified_at = parent.modified_at
        before: list[tuple[Item, dict[str, Any]]] = []
        try:
            project.add_item(item, parent_id=parent_id, index=self._deleted_index)
            if self._parent_modified_at is not None:
                self._parent_collection(project, item).modified_at = self._parent_modified_at
            self._restore_dependency_cleanup(project, before)
        except Exception:
            try:
                if project.find_item(item.id) is item:
                    project.take_out_item(item)
                parent.modified_at = parent_modified_at
                self._put_dependents_back(before)
            except Exception as reverse_error:
                raise CommandStateCorruptedError(f"Restoring item '{item.id}' failed halfway and could not be reversed") from reverse_error
            raise

    def _descendant_removal_payloads(self, item: Item) -> list[dict[str, Any]]:
        """PROJECT_ITEM_REMOVED payloads (without `project`) for every item
        nested under `item`, deepest first. project.remove_item() drops the
        whole subtree, so subscribers keyed on item_id (e.g. the tab closer)
        must hear about each descendant, not only the collection."""
        payloads: list[dict[str, Any]] = []
        if isinstance(item, ItemCollection):
            for child in item.get_items():
                payloads.extend(self._descendant_removal_payloads(child))
                payloads.append({
                    "item_id": child.id,
                    "item_type": type(child).__name__.lower(),
                    "item_name": getattr(child, "name", child.id),
                    "item_data": child.to_dict(),
                })
        return payloads

    def _emit_removed_events(self, project, descendants: list[dict[str, Any]], payload: dict[str, Any]) -> None:
        """Emit PROJECT_ITEM_REMOVED for each removed descendant, then for the
        deleted item itself."""
        for descendant in descendants:
            self.app_state.event_bus.emit(ProjectEvents.PROJECT_ITEM_REMOVED, {"project": project, **descendant})
        self.app_state.event_bus.emit(ProjectEvents.PROJECT_ITEM_REMOVED, {"project": project, **payload})

    def _emit_dependency_update_event(self, item: Item) -> None:
        event = item.dependency_update_event()
        if event is not None:
            name, payload = event
            self.app_context.event_bus.emit(name, payload)

    @override
    def execute(self) -> CommandResult:
        """Execute the delete item command."""
        try:
            # Check if we have a project loaded
            if not self.app_state.has_project:
                self.logger.warning("DeleteItemCommand.execute: no project is currently loaded")
                self.ui_controller.show_warning_message(
                    "Delete Item",
                    "No project is currently loaded."
                )
                return CommandResult.FAILURE

            project = get_current_project(self.app_context)
            if not project:
                self.logger.warning(
                    "DeleteItemCommand.execute: has_project is True but current_project is None"
                )
                return CommandResult.FAILURE

            # Find the item to delete
            item = project.find_item(self.item_id)
            if item is None:
                self.logger.warning("DeleteItemCommand.execute: item '%s' not found", self.item_id)
                self.ui_controller.show_warning_message(
                    "Delete Item",
                    f"Item '{self.item_id}' not found in the project."
                )
                return CommandResult.FAILURE

            item_class = type(item)
            parent_item = project.find_item(item.parent_id) if item.parent_id else None

            # Get item name for user confirmation
            item_name = getattr(item, "name", self.item_id)
            item_type = item_class.__name__.lower()

            # Confirm deletion (skipped when the caller already confirmed a
            # batch operation, e.g. bulk delete in the gallery tab)
            if self.confirm:
                response = self.ui_controller.show_question(
                    "Delete Item",
                    f"Are you sure you want to delete the {item_type} '{item_name}'?"
                )
                if not response:
                    return CommandResult.FAILURE

            # Cascade to any item referencing something this delete is
            # about to remove, before it actually disappears -- otherwise
            # those references silently dangle (see class docstring).
            # to_dict omits child types and in-memory dataset/image payloads, so
            # every item also keeps a detached deep-copy snapshot for undo. Undo
            # state is only stored once the delete has actually succeeded.
            item_data = item.to_dict()
            item_snapshot = deepcopy(item)
            sibling_index = self._sibling_index(project, item)
            parent_modified_at = self._parent_collection(project, item).modified_at
            descendants = self._descendant_removal_payloads(item)
            self._remove_with_rollback(project, item)

            self._deleted_index = sibling_index
            self._parent_modified_at = parent_modified_at
            self.deleted_item_class = item_class
            self.deleted_item_data = item_data
            self._deleted_snapshot = item_snapshot
            self.parent_item = parent_item

            # Emit event
            self._emit_removed_events(project, descendants, {
                "item_id": self.item_id,
                "item_type": item_type,
                "item_name": item_name,
                "item_data": self.deleted_item_data,
            })
            self.logger.info(
                "DeleteItemCommand: Deleted %s '%s' (id=%s)",
                item_type,
                item_name,
                self.item_id
            )
            return CommandResult.SUCCESS

        except Exception as e:
            error_msg = "Couldn't delete item."
            self.logger.exception("DeleteItemCommand Error: %s", error_msg)
            self.ui_controller.show_error_message(
                "Delete Item Error", error_msg, error=e)
            if isinstance(e, CommandStateCorruptedError):
                raise
            return CommandResult.FAILURE

    def undo(self) -> CommandResult:
        """Undo the delete item command."""
        try:
            if (self.deleted_item_data is None or
                self.deleted_item_class is None or
                    not self.app_state.has_project):
                return CommandResult.FAILURE

            project = get_current_project(self.app_context)
            if not project:
                self.logger.warning(
                    "DeleteItemCommand.undo: has_project is True but current_project is None (item_id=%s)",
                    self.item_id,
                )
                return CommandResult.FAILURE

            # Restore the detached snapshot itself: redo() takes a new snapshot
            # before deleting again, so copying it here would only duplicate
            # large payloads (DataFrames, image bytes). Without a snapshot
            # (command built from serialized data only) fall back to from_dict.
            restored_item = (
                self._deleted_snapshot
                if self._deleted_snapshot is not None
                else self.deleted_item_class.from_dict(self.deleted_item_data)
            )

            try:
                self._restore_with_rollback(project, restored_item)
            except CommandStateCorruptedError:
                raise
            except Exception as restore_error:
                # The item is out again and dependents are unlinked, so report
                # ABORTED: the command stays on the undo stack for a retry.
                self.logger.exception("DeleteItemCommand: undo aborted, restore failed (id=%s)", self.item_id)
                self.ui_controller.show_error_message("Undo Error", "Couldn't undo delete item.", error=restore_error)
                return CommandResult.ABORTED

            # Get item info for logging
            item_name = getattr(restored_item, "name", self.item_id)
            item_type = self.deleted_item_class.__name__.lower()

            # Emit event
            self.app_state.event_bus.emit(ProjectEvents.PROJECT_ITEM_ADDED, {
                "project": project,
                "item_id": self.item_id,
                "item_type": item_type,
                "item_name": item_name,
                "item": restored_item
            })
            self.logger.info(
                "DeleteItemCommand: Restored %s '%s' (id=%s)",
                item_type,
                item_name,
                self.item_id
            )
            return CommandResult.SUCCESS

        except Exception as e:
            error_msg = "Couldn't undo delete item."
            self.logger.exception("DeleteItemCommand Undo Error: %s", error_msg)
            self.ui_controller.show_error_message("Undo Error", error_msg, error=e)
            if isinstance(e, CommandStateCorruptedError):
                raise
            return CommandResult.FAILURE

    def redo(self) -> CommandResult:
        """Redo the delete item command."""
        try:
            if (self.deleted_item_data is None or
                self.deleted_item_class is None or
                    not self.app_state.has_project):
                return CommandResult.FAILURE

            project = get_current_project(self.app_context)
            if not project:
                self.logger.warning(
                    "DeleteItemCommand.redo: has_project is True but current_project is None (item_id=%s)",
                    self.item_id,
                )
                return CommandResult.FAILURE

            # Find the restored item and delete it again
            item = project.find_item(self.item_id)
            if item is None:
                self.logger.warning("DeleteItemCommand.redo: item '%s' not found", self.item_id)
                self.ui_controller.show_error_message(
                    "Redo Error", "Couldn't redo delete item: the item is no longer in the project.")
                return CommandResult.FAILURE

            # Re-snapshot the item as it is now, before the cascade touches
            # anything (as execute() does), so a later undo restores the
            # state at redo time rather than at the original delete.
            item_data = item.to_dict()
            item_snapshot = deepcopy(item)
            sibling_index = self._sibling_index(project, item)
            parent_modified_at = self._parent_collection(project, item).modified_at
            descendants = self._descendant_removal_payloads(item)

            try:
                self._remove_with_rollback(project, item)
            except CommandStateCorruptedError:
                raise
            except Exception as remove_error:
                # Nothing was removed and dependents are restored, so report
                # ABORTED: the command stays on the redo stack instead of
                # moving to the undo stack and replaying over a live item.
                self.logger.exception("DeleteItemCommand: redo aborted, removal failed (id=%s)", self.item_id)
                self.ui_controller.show_error_message("Redo Error", "Couldn't redo delete item.", error=remove_error)
                return CommandResult.ABORTED
            self.deleted_item_data = item_data
            self._deleted_index = sibling_index
            self._parent_modified_at = parent_modified_at
            self._deleted_snapshot = item_snapshot

            # Get item info for logging and events
            item_name = getattr(item, "name", self.item_id)
            item_type = self.deleted_item_class.__name__.lower()

            # Emit event
            self._emit_removed_events(project, descendants, {
                "item_id": self.item_id,
                "item_type": item_type,
                "item_name": item_name,
                "item_data": self.deleted_item_data,
            })
            self.logger.info(
                "DeleteItemCommand: Redone deletion of %s '%s' (id=%s)",
                item_type,
                item_name,
                self.item_id
            )
            return CommandResult.SUCCESS

        except Exception as e:
            error_msg = "Couldn't redo delete item."
            self.logger.exception("DeleteItemCommand Redo Error: %s", error_msg)
            self.ui_controller.show_error_message("Redo Error", error_msg, error=e)
            if isinstance(e, CommandStateCorruptedError):
                raise
            return CommandResult.FAILURE

    @override
    def cleanup(self) -> None:
        """Release the deleted-item snapshot and parent reference held for
        undo once this command is dropped from the stacks for good (see
        Command.cleanup)."""
        self.deleted_item_data = None
        self.deleted_item_class = None
        self.parent_item = None
        self._snapshots = {}
        self._deleted_snapshot = None
        self._deleted_index = None
