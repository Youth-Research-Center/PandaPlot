"""Command to duplicate one or more Image items into a target gallery."""

import uuid
from typing import override

from pandaplot.commands.base_command import Command, CommandResult
from pandaplot.commands.project.current_project import get_current_project
from pandaplot.commands.project.item_replay import add_items, latest
from pandaplot.gui.controllers.ui_controller import UIController
from pandaplot.models.events.event_data import ProjectItemAddedData, ProjectItemRemovedData
from pandaplot.models.events.event_types import ProjectEvents
from pandaplot.models.project.items import Image, ImageGallery
from pandaplot.models.project.project import Project
from pandaplot.models.state import AppContext, AppState


class CopyImagesCommand(Command):
    """
    Command to duplicate one or more images into a (possibly different)
    image gallery. Copied-mode images get an independent in-memory byte
    buffer; external-mode images' copies share the same source_file
    reference (no bytes to duplicate).
    """

    def __init__(self, app_context: AppContext, image_ids: list[str], target_gallery_id: str):
        super().__init__()
        self.app_context = app_context
        self.app_state: AppState = app_context.get_app_state()
        self.ui_controller: UIController = app_context.get_ui_controller()

        self.image_ids = image_ids
        self.target_gallery_id = target_gallery_id

        # Store state for undo
        self.created_image_ids: list[str] = []
        self._images: list[Image] = []
        self.project = None

    @override
    def execute(self) -> CommandResult:
        """Execute the copy images command."""
        try:
            self.logger.info("Executing CopyImagesCommand for %d image(s) into gallery %s",
                              len(self.image_ids), self.target_gallery_id)

            if not self.app_state.has_project:
                self.ui_controller.show_warning_message("Copy Images", "Please open or create a project first.")
                return CommandResult.FAILURE

            self.project = get_current_project(self.app_context)
            if not self.project:
                self.logger.warning(
                    "CopyImagesCommand.execute: has_project is True but current_project is None"
                )
                return CommandResult.FAILURE

            target_gallery = self.project.find_item(self.target_gallery_id)
            if not isinstance(target_gallery, ImageGallery):
                self.logger.warning(
                    "CopyImagesCommand.execute: target gallery '%s' not found or not an ImageGallery (got %s)",
                    self.target_gallery_id, type(target_gallery).__name__ if target_gallery else None,
                )
                self.ui_controller.show_error_message(
                    "Copy Images Error", f"Target gallery '{self.target_gallery_id}' not found."
                )
                return CommandResult.FAILURE

            originals = []
            for image_id in self.image_ids:
                original = self.project.find_item(image_id)
                if not isinstance(original, Image):
                    self.logger.warning(
                        "CopyImagesCommand.execute: image '%s' not found or not an Image (got %s)",
                        image_id, type(original).__name__ if original else None,
                    )
                    self.ui_controller.show_error_message(
                        "Copy Images Error", f"Image '{image_id}' not found."
                    )
                    return CommandResult.FAILURE
                originals.append(original)

            new_images = [self._build_copy(original) for original in originals]

            add_items(self.project, new_images, self.target_gallery_id)
            self._images = new_images
            self.created_image_ids = [image.id for image in new_images]
            self._announce_created(self.project)

            self.logger.info("CopyImagesCommand: Copied %d image(s) into gallery %s",
                              len(new_images), self.target_gallery_id)
            return CommandResult.SUCCESS

        except Exception as e:
            error_msg = "Couldn't copy images."
            self.logger.exception("CopyImagesCommand Error: %s", error_msg)
            self.ui_controller.show_error_message("Copy Images Error", error_msg, error=e)
            return CommandResult.FAILURE

    def _build_copy(self, original: Image) -> Image:
        """Build a duplicate Image, independent in-memory bytes for copied mode."""
        copy = Image(
            id=str(uuid.uuid4()), name=original.name, source_file=original.source_file,
            storage_mode=original.storage_mode, image_ext=original.image_ext,
            width=original.width, height=original.height, size_bytes=original.size_bytes,
        )
        if original.storage_mode == "copied":
            copy.set_bytes(original.get_bytes())
        return copy

    def undo(self) -> CommandResult:
        """Undo the copy images command by removing all created copies."""
        try:
            if self.created_image_ids and self.app_state.has_project:
                project = get_current_project(self.app_context)
                if not project:
                    self.logger.warning(
                        "CopyImagesCommand.undo: has_project is True but current_project is None"
                    )
                    return CommandResult.FAILURE

                self._images = [latest(project, image) for image in self._images]
                for image_id in self.created_image_ids:
                    image = project.find_item(image_id)
                    if image is None:
                        continue
                    removed = ProjectItemRemovedData.for_item(project, image)
                    project.remove_item(image)
                    self.app_state.event_bus.emit(ProjectEvents.PROJECT_ITEM_REMOVED, removed.to_dict())

                self.logger.info("Undone copy of %d image(s)", len(self.created_image_ids))
                return CommandResult.SUCCESS
            else:
                # No images were ever created (execute() failed or was never
                # called), so there's nothing to undo.
                return CommandResult.NOOP

        except Exception as e:
            error_msg = "Couldn't undo image copy."
            self.logger.exception(error_msg)
            self.ui_controller.show_error_message("Undo Error", error_msg, error=e)
            return CommandResult.FAILURE

    def redo(self) -> CommandResult:
        """Put the copies execute() made back, under the same ids."""
        if not self._images:
            return CommandResult.FAILURE
        try:
            project = get_current_project(self.app_context)
            if project is None or not isinstance(project.find_item(self.target_gallery_id), ImageGallery):
                self.logger.warning("CopyImagesCommand.redo: target gallery '%s' is not available", self.target_gallery_id)
                return CommandResult.ABORTED
            add_items(project, self._images, self.target_gallery_id)
            self._announce_created(project)
            return CommandResult.SUCCESS
        except Exception as e:
            error_msg = "Couldn't redo image copy."
            self.logger.exception(error_msg)
            self.ui_controller.show_error_message("Redo Error", error_msg, error=e)
            return CommandResult.ABORTED

    def _announce_created(self, project: Project) -> None:
        for image in self._images:
            self.app_state.event_bus.emit(ProjectEvents.PROJECT_ITEM_ADDED, ProjectItemAddedData.for_item(project, image).to_dict())

    @override
    def cleanup(self) -> None:
        """Release the created-image-id bookkeeping and cached project
        reference held for undo once this command is dropped from the
        stacks for good (see Command.cleanup)."""
        self.created_image_ids = []
        self._images = []
        self.project = None
