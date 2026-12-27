"""
Tests for the logging behavior added to MoveItemCommand.execute(). This file
intentionally does not attempt full command coverage -- only the newly-added
warning-log paths, following the mock/fixture conventions used in
tests/commands/project/item/test_delete_item_command.py.
"""

import logging
from unittest.mock import Mock

import pytest

from pandaplot.commands.base_command import CommandResult, CommandStateCorruptedError
from pandaplot.commands.project.item.move_item_command import MoveItemCommand
from pandaplot.gui.controllers.ui_controller import UIController
from pandaplot.models.project import Project
from pandaplot.models.project.items import Dataset, Folder, Image, ImageGallery, Item, ItemCollection, Note
from pandaplot.models.state import AppContext, AppState


class TestMoveItemCommandLogging:
    """Test suite for MoveItemCommand's warning-log paths."""

    @pytest.fixture
    def mock_app_context(self):
        """Create mock app context with all dependencies."""
        app_context = Mock(spec=AppContext)
        app_state = Mock(spec=AppState)
        ui_controller = Mock(spec=UIController)

        app_context.get_app_state.return_value = app_state
        app_context.get_ui_controller.return_value = ui_controller

        app_state.event_bus = Mock()
        app_state.event_bus.emit = Mock()

        return app_context, app_state, ui_controller

    @pytest.fixture
    def sample_project(self):
        """Create a mock project for testing."""
        project = Mock()
        project.find_item = Mock()
        project.remove_item = Mock()
        project.add_item = Mock()
        project.detach_item = Mock(return_value=3)
        project.is_item_or_descendant = Mock(return_value=False)
        project.root = Mock(id="root-id", modified_at="root-modified-at-before")
        return project

    def test_execute_logs_a_warning_when_no_project_loaded(self, mock_app_context, caplog):
        app_context, app_state, _ui_controller = mock_app_context
        app_state.has_project = False

        command = MoveItemCommand(app_context, item_id="item-123", target_folder_id="root")

        with caplog.at_level(logging.WARNING):
            result = command.execute()

        assert "MoveItemCommand.execute" in caplog.text
        assert result is CommandResult.FAILURE

    def test_execute_logs_a_warning_when_current_project_is_none(self, mock_app_context, caplog):
        app_context, app_state, _ui_controller = mock_app_context
        app_state.has_project = True
        app_state.current_project = None

        command = MoveItemCommand(app_context, item_id="item-123", target_folder_id="root")

        with caplog.at_level(logging.WARNING):
            result = command.execute()

        assert "MoveItemCommand.execute" in caplog.text
        assert result is CommandResult.FAILURE

    def test_execute_logs_a_warning_when_no_item_id_specified(self, mock_app_context, sample_project, caplog):
        app_context, app_state, _ui_controller = mock_app_context
        app_state.has_project = True
        app_state.current_project = sample_project

        command = MoveItemCommand(app_context, item_id=None, target_folder_id="root")

        with caplog.at_level(logging.WARNING):
            result = command.execute()

        assert "MoveItemCommand.execute" in caplog.text
        assert result is CommandResult.FAILURE

    def test_execute_logs_a_warning_when_item_not_found(self, mock_app_context, sample_project, caplog):
        app_context, app_state, _ui_controller = mock_app_context
        app_state.has_project = True
        app_state.current_project = sample_project
        sample_project.find_item.return_value = None

        command = MoveItemCommand(app_context, item_id="missing-item", target_folder_id="root")

        with caplog.at_level(logging.WARNING):
            result = command.execute()

        assert "missing-item" in caplog.text
        assert result is CommandResult.FAILURE

    def test_execute_returns_failure_when_target_folder_does_not_exist(self, mock_app_context, sample_project):
        app_context, app_state, _ui_controller = mock_app_context
        app_state.has_project = True
        app_state.current_project = sample_project

        item = Mock()
        item.name = "Some Item"

        def find_item(item_id):
            if item_id == "item-123":
                return item
            return None  # target folder lookup misses

        sample_project.find_item.side_effect = find_item
        sample_project.items_index = {"item-123": item}

        command = MoveItemCommand(
            app_context, item_id="item-123", target_folder_id="missing-folder"
        )

        result = command.execute()

        assert result is CommandResult.FAILURE
        sample_project.detach_item.assert_not_called()
        sample_project.add_item.assert_not_called()

    def test_execute_rejects_moving_an_item_into_itself_or_a_descendant(self, mock_app_context, sample_project):
        """With subtree-preserving detach_item(), allowing this would attach
        the item under its own descendant, creating a cyclic parent/child
        graph (see #374 review). Must fail before anything is mutated."""
        app_context, app_state, _ui_controller = mock_app_context
        app_state.has_project = True
        app_state.current_project = sample_project

        item = Mock()
        item.name = "Some Item"
        target_folder = Mock()
        target_folder.name = "Descendant Folder"

        def find_item(item_id):
            if item_id == "item-123":
                return item
            return target_folder

        sample_project.find_item.side_effect = find_item
        sample_project.is_item_or_descendant.return_value = True

        command = MoveItemCommand(
            app_context, item_id="item-123", source_folder_id="root", target_folder_id="descendant-folder"
        )

        result = command.execute()

        assert result is CommandResult.FAILURE
        sample_project.is_item_or_descendant.assert_called_once_with(item, "descendant-folder")
        sample_project.detach_item.assert_not_called()
        sample_project.add_item.assert_not_called()

    def test_execute_returns_success_when_move_succeeds(self, mock_app_context, sample_project):
        app_context, app_state, _ui_controller = mock_app_context
        app_state.has_project = True
        app_state.current_project = sample_project

        item = Mock()
        item.name = "Some Item"
        sample_project.find_item.return_value = item

        command = MoveItemCommand(
            app_context, item_id="item-123", source_folder_id="root", target_folder_id="root"
        )

        result = command.execute()

        assert result is CommandResult.SUCCESS
        assert command.move_performed is True
        sample_project.detach_item.assert_called_once_with(item)
        sample_project.add_item.assert_called_once_with(item, parent_id=None)

    def test_execute_restores_item_to_source_when_add_to_target_fails(self, mock_app_context, sample_project):
        """If add_item() to the target raises after detach_item() already
        succeeded, the item must be re-added to its original parent (at its
        original sibling position) rather than left orphaned, and
        move_performed must stay False so undo() correctly no-ops instead of
        silently doing nothing about a lost item."""
        app_context, app_state, _ui_controller = mock_app_context
        app_state.has_project = True
        app_state.current_project = sample_project

        item = Mock()
        item.name = "Some Item"
        source_folder = Mock(modified_at="source-modified-at-before")

        def find_item(item_id):
            if item_id == "item-123":
                return item
            return source_folder

        sample_project.find_item.side_effect = find_item
        sample_project.add_item.side_effect = [RuntimeError("boom"), None]

        command = MoveItemCommand(
            app_context, item_id="item-123", source_folder_id="source-folder", target_folder_id="root"
        )

        with pytest.raises(RuntimeError):
            command.execute()

        show_error = _ui_controller.show_error_message
        show_error.assert_called_once()
        assert show_error.call_args.args == ("Move Item Error", "Couldn't move 'Some Item'.")
        assert str(show_error.call_args.kwargs["error"]) == "boom"
        assert command.move_performed is False
        sample_project.detach_item.assert_called_once_with(item)
        assert sample_project.add_item.call_args_list == [
            ((item,), {"parent_id": None}),
            ((item,), {"parent_id": "source-folder", "index": 3}),
        ]
        # The rollback restores the source folder's original modified_at too
        # -- the compensating add_item() must be a true no-op, not just a
        # membership restore (see #374 review comment).
        assert source_folder.modified_at == "source-modified-at-before"

    def test_execute_raises_corrupted_when_rollback_itself_also_fails(self, mock_app_context, sample_project):
        """#376: the item is in neither folder, which callers must be able to
        tell apart from an ordinary, rolled-back failure."""
        app_context, app_state, _ui_controller = mock_app_context
        app_state.has_project = True
        app_state.current_project = sample_project
        sample_project.add_item.side_effect = [RuntimeError("boom"), RuntimeError("put back failed")]

        command = MoveItemCommand(
            app_context, item_id="item-123", source_folder_id="source-folder", target_folder_id="root"
        )

        with pytest.raises(CommandStateCorruptedError) as raised:
            command.execute()
        assert str(raised.value.__cause__) == "put back failed"
        assert command.move_performed is False

    def test_undo_returns_noop_when_move_was_never_performed(self, mock_app_context):
        app_context, app_state, _ui_controller = mock_app_context
        app_state.has_project = True

        command = MoveItemCommand(app_context, item_id="item-123", target_folder_id="root")
        # move_performed defaults to False -- execute() never succeeded.

        assert command.undo() is CommandResult.NOOP

    def test_undo_returns_success_after_a_successful_move(self, mock_app_context, sample_project):
        app_context, app_state, _ui_controller = mock_app_context
        app_state.has_project = True
        app_state.current_project = sample_project

        item = Mock()
        item.name = "Some Item"
        sample_project.find_item.return_value = item

        command = MoveItemCommand(
            app_context, item_id="item-123", source_folder_id="root", target_folder_id="root"
        )
        assert command.execute() is CommandResult.SUCCESS

        assert command.undo() is CommandResult.SUCCESS

    def test_undo_restores_item_to_target_when_re_add_to_source_fails(self, mock_app_context, sample_project):
        """Mirrors the execute() rollback: if re-adding the item to its
        original folder raises during undo(), the item must go back to the
        folder undo() found it in (the move's target) rather than being
        orphaned. Since that rollback succeeds, no net project-state change
        occurred, so the result must be ABORTED (retryable) rather than
        FAILURE -- FAILURE would make CommandExecutor.undo() move this
        command to the redo stack as if it had actually been undone, even
        though the item never left the target folder (see PR #373 review)."""
        app_context, app_state, _ui_controller = mock_app_context
        app_state.has_project = True
        app_state.current_project = sample_project

        item = Mock()
        item.name = "Some Item"
        sample_project.find_item.return_value = item

        command = MoveItemCommand(
            app_context, item_id="item-123", source_folder_id="source-folder", target_folder_id="root"
        )
        assert command.execute() is CommandResult.SUCCESS

        sample_project.detach_item.reset_mock()
        sample_project.add_item.reset_mock()
        sample_project.add_item.side_effect = [RuntimeError("boom"), None]

        result = command.undo()

        assert result is CommandResult.ABORTED
        sample_project.detach_item.assert_called_once_with(item)
        assert sample_project.add_item.call_args_list == [
            ((item,), {"parent_id": "source-folder", "index": 3}),
            ((item,), {"parent_id": None, "index": 3}),
        ]

    def test_undo_reraises_when_rollback_itself_also_fails(self, mock_app_context, sample_project):
        """If the compensating add_item() back to the target *also* raises,
        the item is genuinely orphaned (removed from its old location, never
        successfully re-added anywhere) -- a real uncertain state, unlike the
        recovered case above. Swallowing this as an ordinary FAILURE would
        let CommandExecutor.undo() move the command to the redo stack and
        leave the rest of history untouched, even though only an exception
        triggers the history invalidation this uncertain state actually
        needs -- so undo() must re-raise here, matching what redo() already
        does for the equivalent double-failure (see PR #373 review)."""
        app_context, app_state, _ui_controller = mock_app_context
        app_state.has_project = True
        app_state.current_project = sample_project

        item = Mock()
        item.name = "Some Item"
        sample_project.find_item.return_value = item

        command = MoveItemCommand(
            app_context, item_id="item-123", source_folder_id="source-folder", target_folder_id="root"
        )
        assert command.execute() is CommandResult.SUCCESS

        sample_project.add_item.reset_mock()
        sample_project.add_item.side_effect = [RuntimeError("boom"), RuntimeError("put back failed")]

        with pytest.raises(CommandStateCorruptedError) as raised:
            command.undo()
        put_back_error = raised.value.__cause__
        assert put_back_error is not None
        assert str(put_back_error) == "put back failed"
        assert str(put_back_error.__context__) == "boom"

    def test_redo_returns_aborted_when_add_to_target_fails_but_rollback_succeeds(self, mock_app_context, sample_project):
        """redo() delegates to execute(); when execute()'s own rollback
        recovers (item put back in the source folder, no net change), redo()
        must report ABORTED instead of letting the exception propagate --
        otherwise CommandExecutor.redo() would invalidate the entire
        undo/redo history for what was actually a no-op (see PR #373
        review)."""
        app_context, app_state, _ui_controller = mock_app_context
        app_state.has_project = True
        app_state.current_project = sample_project

        item = Mock()
        item.name = "Some Item"
        sample_project.find_item.return_value = item
        sample_project.add_item.side_effect = [RuntimeError("boom"), None]

        command = MoveItemCommand(
            app_context, item_id="item-123", source_folder_id="source-folder", target_folder_id="root"
        )

        assert command.redo() is CommandResult.ABORTED
        assert command.move_performed is False

    def test_redo_reraises_when_rollback_itself_also_fails(self, mock_app_context, sample_project):
        """If the recovery add_item() also raises, the item's state is
        genuinely uncertain, so redo() must let the exception propagate
        (letting CommandExecutor invalidate history) rather than report
        ABORTED."""
        app_context, app_state, _ui_controller = mock_app_context
        app_state.has_project = True
        app_state.current_project = sample_project

        item = Mock()
        item.name = "Some Item"
        sample_project.find_item.return_value = item
        sample_project.add_item.side_effect = [RuntimeError("boom"), RuntimeError("put back failed")]

        command = MoveItemCommand(
            app_context, item_id="item-123", source_folder_id="source-folder", target_folder_id="root"
        )

        with pytest.raises(CommandStateCorruptedError) as raised:
            command.redo()
        put_back_error = raised.value.__cause__
        assert put_back_error is not None
        assert str(put_back_error) == "put back failed"
        assert str(put_back_error.__context__) == "boom"

    def test_redo_returns_aborted_when_execute_fails_validation_without_mutating(self, mock_app_context):
        """redo() delegates to execute(); a FAILURE returned (not raised) by
        execute() means one of its early guard checks refused before
        detach_item() ever ran -- nothing was mutated. redo() must translate
        that to ABORTED so CommandExecutor keeps the still-undone command on
        the redo stack, instead of forwarding a bare FAILURE that
        CommandExecutor would move to the undo stack as if it had actually
        been redone (see PR #373 review)."""
        app_context, app_state, _ui_controller = mock_app_context
        app_state.has_project = False

        command = MoveItemCommand(app_context, item_id="item-123", target_folder_id="root")

        assert command.redo() is CommandResult.ABORTED

    def test_cleanup_is_a_noop_that_keeps_move_state(self, mock_app_context):
        app_context, _app_state, _ui_controller = mock_app_context

        command = MoveItemCommand(app_context, item_id="item-123", target_folder_id="root")
        command.move_performed = True
        state_before = dict(vars(command))

        assert command.cleanup() is None

        assert vars(command) == state_before
        assert command.move_performed is True


class TestMoveItemCommandSubtreePreservation:
    """Integration-style tests against a real Project/ItemCollection (no
    mocking of project.detach_item()/add_item()) covering the #374 bug:
    dragging a non-empty folder to a new location used to silently delete
    its entire descendant subtree, because execute()/undo() used
    remove_item() (which recursively tears down and forgets an
    ItemCollection's children) for what is really just a reparent."""

    @pytest.fixture
    def mock_app_context(self):
        app_context = Mock(spec=AppContext)
        app_state = Mock(spec=AppState)
        ui_controller = Mock(spec=UIController)

        app_context.get_app_state.return_value = app_state
        app_context.get_ui_controller.return_value = ui_controller

        app_state.event_bus = Mock()
        app_state.event_bus.emit = Mock()
        app_state.has_project = True

        return app_context, app_state, ui_controller

    @pytest.fixture
    def project_with_nested_folder(self, mock_app_context):
        """Root -> old_folder -> folder -> [child_note, child_folder -> grandchild]
        Root -> new_folder (empty)"""
        _, app_state, _ = mock_app_context
        project = Project(name="Test Project")
        app_state.current_project = project

        old_folder = ItemCollection(name="Old Folder")
        new_folder = ItemCollection(name="New Folder")
        folder = ItemCollection(name="F")
        child_note = Item(name="child note")
        child_folder = ItemCollection(name="child folder")
        grandchild = Item(name="grandchild")

        project.add_item(old_folder)
        project.add_item(new_folder)
        project.add_item(folder, old_folder.id)
        project.add_item(child_note, folder.id)
        project.add_item(child_folder, folder.id)
        project.add_item(grandchild, child_folder.id)

        return project, old_folder, new_folder, folder, child_note, child_folder, grandchild

    def test_moving_a_non_empty_folder_preserves_its_subtree(self, mock_app_context, project_with_nested_folder):
        app_context, _, _ = mock_app_context
        project, old_folder, new_folder, folder, child_note, child_folder, grandchild = project_with_nested_folder

        command = MoveItemCommand(
            app_context, item_id=folder.id, source_folder_id=old_folder.id, target_folder_id=new_folder.id
        )

        assert command.execute() is CommandResult.SUCCESS

        assert folder in new_folder.get_items()
        assert folder not in old_folder.get_items()
        # The entire subtree must still be there -- this is the data-loss
        # bug reported in #374.
        assert folder.get_items() == [child_note, child_folder]
        assert child_folder.get_items() == [grandchild]
        for descendant in (child_note, child_folder, grandchild):
            assert descendant.id in project.items_index

    def test_undoing_a_folder_move_preserves_its_subtree(self, mock_app_context, project_with_nested_folder):
        app_context, _, _ = mock_app_context
        project, old_folder, new_folder, folder, child_note, child_folder, grandchild = project_with_nested_folder

        command = MoveItemCommand(
            app_context, item_id=folder.id, source_folder_id=old_folder.id, target_folder_id=new_folder.id
        )
        assert command.execute() is CommandResult.SUCCESS

        assert command.undo() is CommandResult.SUCCESS

        assert folder in old_folder.get_items()
        assert folder not in new_folder.get_items()
        assert folder.get_items() == [child_note, child_folder]
        assert child_folder.get_items() == [grandchild]
        for descendant in (child_note, child_folder, grandchild):
            assert descendant.id in project.items_index

    def test_rollback_after_failed_move_restores_folder_and_its_subtree(
        self, mock_app_context, project_with_nested_folder
    ):
        """If add_item() to the target raises, the compensating rollback
        must restore the folder (with its whole subtree intact) to its
        original parent, at its original sibling position, with the
        parent's modified_at unchanged -- a true no-op, not just a
        membership restore (see #374 review comment)."""
        app_context, _, _ = mock_app_context
        project, old_folder, new_folder, folder, child_note, child_folder, grandchild = project_with_nested_folder

        sibling = Item(name="sibling")
        project.add_item(sibling, old_folder.id)
        old_folder_modified_at_before = old_folder.modified_at

        command = MoveItemCommand(
            app_context, item_id=folder.id, source_folder_id=old_folder.id, target_folder_id=new_folder.id
        )

        original_add_item = Project.add_item
        call_count = {"n": 0}

        def flaky_add_item(self, item, parent_id=None, index=None):
            call_count["n"] += 1
            if call_count["n"] == 1:
                raise RuntimeError("boom")
            return original_add_item(self, item, parent_id=parent_id, index=index)

        Project.add_item = flaky_add_item
        try:
            with pytest.raises(RuntimeError):
                command.execute()
        finally:
            Project.add_item = original_add_item

        assert command.move_performed is False
        assert folder in old_folder.get_items()
        assert list(old_folder.get_items()) == [folder, sibling]
        assert folder.get_items() == [child_note, child_folder]
        assert child_folder.get_items() == [grandchild]
        for descendant in (child_note, child_folder, grandchild):
            assert descendant.id in project.items_index
        assert old_folder.modified_at == old_folder_modified_at_before

    def test_execute_rejects_moving_a_folder_into_its_own_descendant(
        self, mock_app_context, project_with_nested_folder
    ):
        """With subtree-preserving detach_item(), moving `folder` under its
        own `child_folder` would attach folder -> child_folder -> folder,
        a cyclic parent/child graph that recursive traversals (remove_item(),
        to_dict()) would loop over forever (#374 review). Must be rejected
        before anything is mutated."""
        app_context, _, _ = mock_app_context
        _project, old_folder, _new_folder, folder, child_note, child_folder, grandchild = project_with_nested_folder

        command = MoveItemCommand(
            app_context, item_id=folder.id, source_folder_id=old_folder.id, target_folder_id=child_folder.id
        )

        result = command.execute()

        assert result is CommandResult.FAILURE
        assert command.move_performed is False
        # Nothing was mutated -- folder is still exactly where it started.
        assert folder in old_folder.get_items()
        assert folder.get_items() == [child_note, child_folder]
        assert child_folder.get_items() == [grandchild]

    def test_execute_rejects_moving_a_folder_into_itself(self, mock_app_context, project_with_nested_folder):
        app_context, _, _ = mock_app_context
        _project, old_folder, _new_folder, folder, _child_note, _child_folder, _grandchild = project_with_nested_folder

        command = MoveItemCommand(
            app_context, item_id=folder.id, source_folder_id=old_folder.id, target_folder_id=folder.id
        )

        result = command.execute()

        assert result is CommandResult.FAILURE
        assert command.move_performed is False
        assert folder in old_folder.get_items()

    def test_undo_restores_original_sibling_order_among_source_folder_items(
        self, mock_app_context, project_with_nested_folder
    ):
        """A successful undo() must restore `item`'s exact prior sibling
        position, not just its membership in the source folder -- moving the
        first of [folder, sibling] and undoing must reproduce
        [folder, sibling], not [sibling, folder] (#374 review)."""
        app_context, _, _ = mock_app_context
        project, old_folder, new_folder, folder, _child_note, _child_folder, _grandchild = project_with_nested_folder

        sibling = Item(name="sibling")
        project.add_item(sibling, old_folder.id)
        assert list(old_folder.get_items()) == [folder, sibling]

        command = MoveItemCommand(
            app_context, item_id=folder.id, source_folder_id=old_folder.id, target_folder_id=new_folder.id
        )
        assert command.execute() is CommandResult.SUCCESS

        assert command.undo() is CommandResult.SUCCESS

        assert list(old_folder.get_items()) == [folder, sibling]


class TestMoveItemCommandGalleryTarget:
    """An image gallery only holds images and other galleries."""

    @pytest.fixture
    def context(self):
        app_context = Mock(spec=AppContext)
        app_state = Mock(spec=AppState)
        ui_controller = Mock(spec=UIController)
        app_context.get_app_state.return_value = app_state
        app_context.get_ui_controller.return_value = ui_controller
        app_state.event_bus = Mock()
        app_state.has_project = True
        return app_context, app_state, ui_controller

    @pytest.mark.parametrize("make_item", [lambda: Note(name="n"), lambda: Folder(name="f"), lambda: Dataset(name="d")])
    def test_execute_rejects_non_image_items_without_mutating(self, context, make_item):
        app_context, app_state, ui_controller = context
        project = Project(name="P")
        app_state.current_project = project
        gallery = ImageGallery(name="G")
        item = make_item()
        project.add_item(gallery)
        project.add_item(item)

        result = MoveItemCommand(app_context, item_id=item.id, source_folder_id="root", target_folder_id=gallery.id).execute()

        assert result is CommandResult.FAILURE
        assert item.parent_id == project.root.id
        assert item.id not in gallery.items
        ui_controller.show_error_message.assert_called_once()

    @pytest.mark.parametrize("make_item", [lambda: Image(name="i"), lambda: ImageGallery(name="album")])
    def test_execute_accepts_images_and_albums(self, context, make_item):
        app_context, app_state, _ui_controller = context
        project = Project(name="P")
        app_state.current_project = project
        gallery = ImageGallery(name="G")
        item = make_item()
        project.add_item(gallery)
        project.add_item(item)

        command = MoveItemCommand(app_context, item_id=item.id, source_folder_id="root", target_folder_id=gallery.id)

        assert command.execute() is CommandResult.SUCCESS
        assert item.parent_id == gallery.id
        assert command.undo() is CommandResult.SUCCESS
        assert item.parent_id == project.root.id
        assert command.redo() is CommandResult.SUCCESS
        assert item.parent_id == gallery.id
