import uuid
from typing import override

from pandaplot.commands.base_command import Command, CommandResult
from pandaplot.commands.project.current_project import get_current_project
from pandaplot.commands.project.require_project import ensure_project_or_offer_create
from pandaplot.gui.controllers.ui_controller import UIController
from pandaplot.models.events.event_types import ProjectEvents
from pandaplot.models.project.items import ImageGallery
from pandaplot.models.state import AppContext, AppState


class CreateImageGalleryCommand(Command):
    """
    Command to create a new image gallery (or, when parent_id points at an
    existing gallery, a nested album) in the project structure.
    """

    def __init__(self, app_context: AppContext, gallery_name: str | None = None, parent_id: str | None = None,
                 *, gallery_id: str | None = None):
        super().__init__()
        self.app_context = app_context
        self.app_state: AppState = app_context.get_app_state()
        self.ui_controller: UIController = app_context.get_ui_controller()

        self.gallery_name = gallery_name
        self.parent_id = parent_id
        # Lets a caller (e.g. a CompositeCommand also creating an image inside
        # this gallery) know the new gallery's id before the command runs.
        self._requested_gallery_id = gallery_id

        # Store state for undo
        self.created_gallery_id = None
        self.created_gallery = None
        self.project = None

    @override
    def execute(self) -> CommandResult:
        """Execute the create image gallery command."""
        try:
            self.logger.info("Executing CreateImageGalleryCommand")
            if get_current_project(self.app_context) is None:
                self.logger.warning("CreateImageGalleryCommand.execute: no project is currently loaded")
                if not ensure_project_or_offer_create(
                    self.app_context, "Create Image Gallery",
                    "Creating an image gallery requires a project. Create a new project to continue?",
                ):
                    return CommandResult.FAILURE

            self.project = get_current_project(self.app_context)
            if not self.project:
                self.logger.warning(
                    "CreateImageGalleryCommand.execute: has_project is True but current_project is None"
                )
                return CommandResult.FAILURE

            if not self.gallery_name:
                existing_galleries = [item for item in self.project.get_all_items()
                                       if isinstance(item, ImageGallery)]
                gallery_count = len(existing_galleries) + 1
                gallery_name = f"New Image Gallery {gallery_count}"
            else:
                gallery_name = self.gallery_name.strip()

            if not gallery_name:
                self.logger.warning(
                    "CreateImageGalleryCommand.execute: gallery name is empty (parent_id=%s)", self.parent_id
                )
                self.ui_controller.show_warning_message(
                    "Create Image Gallery",
                    "Gallery name cannot be empty."
                )
                return CommandResult.FAILURE

            self.created_gallery_id = self._requested_gallery_id or str(uuid.uuid4())
            self.created_gallery = ImageGallery(
                id=self.created_gallery_id,
                name=gallery_name
            )

            self.project.add_item(self.created_gallery, parent_id=self.parent_id)

            self.app_state.event_bus.emit(ProjectEvents.PROJECT_ITEM_ADDED, {
                "project": self.project,
                "gallery_id": self.created_gallery_id,
                "gallery_name": gallery_name,
                "parent_id": self.parent_id,
                "gallery": self.created_gallery
            })
            self.logger.info(
                "CreateImageGalleryCommand: Created gallery '%s' (id=%s) under parent %s",
                gallery_name, self.created_gallery_id, self.parent_id or "root"
            )
            return CommandResult.SUCCESS

        except Exception as e:
            error_msg = "Couldn't create image gallery."
            self.logger.exception("CreateImageGalleryCommand Error: %s", error_msg)
            self.ui_controller.show_error_message("Create Image Gallery Error", error_msg, error=e)
            return CommandResult.FAILURE

    @override
    def undo(self) -> CommandResult:
        """Undo the create image gallery command."""
        try:
            if self.created_gallery_id and self.app_state.has_project:
                project = get_current_project(self.app_context)
                if not project:
                    self.logger.warning(
                        "CreateImageGalleryCommand.undo: has_project is True but current_project is None (gallery id=%s)",
                        self.created_gallery_id,
                    )
                    return CommandResult.FAILURE

                gallery = project.find_item(self.created_gallery_id)
                if gallery is None:
                    self.logger.warning(
                        "CreateImageGalleryCommand.undo: gallery '%s' not found", self.created_gallery_id
                    )
                    self.ui_controller.show_error_message(
                        "Undo Error", "Couldn't undo create image gallery: the gallery is no longer in the project.")
                    return CommandResult.FAILURE

                project.remove_item(gallery)
                # Keep the gallery the project held for redo(): undoing a delete replaces ours with a copy.
                self.created_gallery = gallery

                self.app_state.event_bus.emit(ProjectEvents.PROJECT_ITEM_REMOVED, {
                    "project": project,
                    "item_id": self.created_gallery_id,
                    "gallery_id": self.created_gallery_id,
                    "gallery": self.created_gallery
                })
                self.logger.info(
                    "CreateImageGalleryCommand: Undo creation of gallery id=%s (name=%s)",
                    self.created_gallery_id,
                    getattr(self.created_gallery, "name", "<unknown>")
                )
                return CommandResult.SUCCESS
            else:
                # The gallery was never actually created (execute() failed or
                # was never called), so there's nothing to undo.
                return CommandResult.NOOP

        except Exception as e:
            error_msg = "Couldn't undo create image gallery."
            self.logger.exception("CreateImageGalleryCommand Undo Error: %s", error_msg)
            self.ui_controller.show_error_message("Undo Error", error_msg, error=e)
            return CommandResult.FAILURE

    @override
    def redo(self) -> CommandResult:
        """Redo the create image gallery command."""
        try:
            if self.created_gallery_id and self.created_gallery is not None and self.app_state.has_project:
                project = get_current_project(self.app_context)
                if not project:
                    self.logger.warning(
                        "CreateImageGalleryCommand.redo: has_project is True but current_project is None"
                    )
                    return CommandResult.FAILURE

                project.add_item(self.created_gallery, parent_id=self.parent_id)

                self.app_state.event_bus.emit(ProjectEvents.PROJECT_ITEM_ADDED, {
                    "project": project,
                    "gallery_id": self.created_gallery_id,
                    "gallery_name": self.created_gallery.name,
                    "parent_id": self.parent_id,
                    "gallery": self.created_gallery
                })
                self.logger.info(
                    "CreateImageGalleryCommand: Redo creation of gallery '%s' (id=%s) under parent %s",
                    self.created_gallery.name, self.created_gallery_id, self.parent_id or "root"
                )
                return CommandResult.SUCCESS
            else:
                return CommandResult.FAILURE

        except Exception as e:
            error_msg = "Couldn't redo create image gallery."
            self.logger.exception("CreateImageGalleryCommand Redo Error: %s", error_msg)
            self.ui_controller.show_error_message("Redo Error", error_msg, error=e)
            return CommandResult.FAILURE

    @override
    def cleanup(self) -> None:
        """Release the cached project reference held during creation once
        this command is dropped from the stacks for good (see
        Command.cleanup)."""
        self.project = None
