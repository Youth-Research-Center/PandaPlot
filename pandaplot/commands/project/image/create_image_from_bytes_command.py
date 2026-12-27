"""Command to create an Image item from already-in-memory PNG bytes (e.g.
a rendered chart snapshot) -- unlike ImportImagesCommand, which only
imports from a local file path or URL."""

import uuid
from typing import override

from pandaplot.commands.base_command import Command, CommandResult
from pandaplot.commands.project.current_project import get_current_project
from pandaplot.gui.controllers.ui_controller import UIController
from pandaplot.models.events.event_types import ProjectEvents
from pandaplot.models.project.items import Image, ImageGallery
from pandaplot.models.state import AppContext, AppState


class CreateImageFromBytesCommand(Command):
    """Adds one Image item, built from `png_bytes`, into the gallery
    `gallery_id`; undoable/redoable."""

    def __init__(self, app_context: AppContext, gallery_id: str, name: str,
                 png_bytes: bytes, width: int, height: int, note_id: str | None = None,
                 source_chart_id: str | None = None, render_dpi: int | None = None, image_id: str | None = None):
        super().__init__()
        self.app_context = app_context
        self.app_state: AppState = app_context.get_app_state()
        self.ui_controller: UIController = app_context.get_ui_controller()

        self.gallery_id = gallery_id
        self.name = name
        self.png_bytes = png_bytes
        self.width = width
        self.height = height
        self.note_id = note_id
        self.source_chart_id = source_chart_id
        self.render_dpi = render_dpi
        # A caller that must reference the image in the same undo step (e.g. a
        # note reference) needs its id before execute(); None mints one then.
        self._preassigned_image_id = image_id

        self.created_image_id: str | None = None
        self.created_image: Image | None = None
        self.project = None

    @override
    def execute(self) -> CommandResult:
        try:
            if not self.app_state.has_project:
                self.ui_controller.show_warning_message("Insert Chart", "Please open or create a project first.")
                return CommandResult.FAILURE

            self.project = get_current_project(self.app_context)
            if not self.project:
                self.logger.warning("CreateImageFromBytesCommand.execute: has_project True but current_project None")
                return CommandResult.FAILURE

            gallery = self.project.find_item(self.gallery_id)
            if not isinstance(gallery, ImageGallery):
                self.logger.warning(
                    "CreateImageFromBytesCommand.execute: gallery '%s' not found or not an ImageGallery",
                    self.gallery_id,
                )
                self.ui_controller.show_error_message(
                    "Insert Chart Error", f"Gallery '{self.gallery_id}' not found."
                )
                return CommandResult.FAILURE

            image_id = self._preassigned_image_id or str(uuid.uuid4())
            self.created_image = Image(
                id=image_id, name=self.name, storage_mode="copied",
                image_ext="png", width=self.width, height=self.height,
                size_bytes=len(self.png_bytes), note_id=self.note_id, source_chart_id=self.source_chart_id,
                render_dpi=self.render_dpi,
            )
            self.created_image.set_bytes(self.png_bytes)

            self.project.add_item(self.created_image, parent_id=self.gallery_id)
            self.created_image_id = image_id

            self.app_state.event_bus.emit(ProjectEvents.PROJECT_ITEM_ADDED, {
                "project": self.project,
                "image_id": self.created_image_id,
                "image_name": self.name,
                "parent_id": self.gallery_id,
                "image": self.created_image,
            })
            self.logger.info(
                "CreateImageFromBytesCommand: created image '%s' (id=%s) in gallery %s",
                self.name, self.created_image_id, self.gallery_id,
            )
            return CommandResult.SUCCESS

        except Exception as e:
            error_msg = "Couldn't create image."
            self.logger.exception("CreateImageFromBytesCommand Error: %s", error_msg)
            self.ui_controller.show_error_message("Insert Chart Error", error_msg, error=e)
            return CommandResult.FAILURE

    @override
    def undo(self) -> CommandResult:
        try:
            if not (self.created_image_id and self.app_state.has_project):
                return CommandResult.NOOP
            project = get_current_project(self.app_context)
            if not project:
                return CommandResult.FAILURE
            image = project.find_item(self.created_image_id)
            if image is None:
                self.logger.warning("CreateImageFromBytesCommand.undo: image '%s' not found", self.created_image_id)
                self.ui_controller.show_error_message(
                    "Undo Error", "Couldn't undo inserting the chart image: it is no longer in the project.")
                return CommandResult.FAILURE
            project.remove_item(image)
            # Keep the image the project held for redo(): undoing a delete replaces ours with a copy.
            if isinstance(image, Image):
                self.created_image = image
            self.app_state.event_bus.emit(ProjectEvents.PROJECT_ITEM_REMOVED, {
                "project": project, "item_id": self.created_image_id, "image_id": self.created_image_id,
                "image": self.created_image,
            })
            return CommandResult.SUCCESS
        except Exception as e:
            self.logger.exception("CreateImageFromBytesCommand Undo Error")
            self.ui_controller.show_error_message("Undo Error", "Couldn't undo inserting the chart image.", error=e)
            return CommandResult.FAILURE

    @override
    def redo(self) -> CommandResult:
        try:
            if not (self.created_image_id and self.created_image is not None and self.app_state.has_project):
                return CommandResult.FAILURE
            project = get_current_project(self.app_context)
            if not project:
                return CommandResult.FAILURE
            project.add_item(self.created_image, parent_id=self.gallery_id)
            self.app_state.event_bus.emit(ProjectEvents.PROJECT_ITEM_ADDED, {
                "project": project, "image_id": self.created_image_id, "image_name": self.name,
                "parent_id": self.gallery_id, "image": self.created_image,
            })
            return CommandResult.SUCCESS
        except Exception as e:
            self.logger.exception("CreateImageFromBytesCommand Redo Error")
            self.ui_controller.show_error_message("Redo Error", "Couldn't redo inserting the chart image.", error=e)
            return CommandResult.FAILURE

    @override
    def cleanup(self) -> None:
        self.project = None
