import os
from collections.abc import Callable
from functools import partial
from typing import Any, ClassVar, override

import pandas as pd

from pandaplot.commands.base_command import Command, CommandResult
from pandaplot.commands.project.current_project import get_current_project
from pandaplot.gui.controllers.ui_controller import UIController
from pandaplot.models.project.items.dataset import Dataset
from pandaplot.models.state.app_context import AppContext
from pandaplot.models.state.app_state import AppState
from pandaplot.services.data_export.dataset_writers import write_excel, write_html, write_json_records
from pandaplot.services.qtasks import TaskScheduler
from pandaplot.utils.atomic_file import replace_on_success
from pandaplot.utils.error_messages import describe_error, describe_failure


class ExportDatasetCommand(Command):
    """
    Command to export dataset to various file formats supported by pandas.
    """

    SUPPORTED_FORMATS: ClassVar[dict[str, dict[str, Any]]] = {
        "CSV (Comma Separated Values)": {
            "extension": ".csv",
            "method": "to_csv",
            "kwargs": {"index": False},
            "description": "CSV files"
        },
        "TSV (Tab Separated Values)": {
            "extension": ".tsv",
            "method": "to_csv",
            "kwargs": {"sep": "\t", "index": False},
            "description": "TSV files"
        },
        "Excel Workbook": {
            "extension": ".xlsx",
            "method": "to_excel",
            "kwargs": {},
            "description": "Excel files"
        },
        "JSON (Records format)": {
            "extension": ".json",
            "method": "to_json",
            "kwargs": {},
            "description": "JSON files"
        },
        "Parquet": {
            "extension": ".parquet",
            "method": "to_parquet",
            "kwargs": {"index": False},
            "description": "Parquet files"
        },
        "HTML Table": {
            "extension": ".html",
            "method": "to_html",
            "kwargs": {},
            "description": "HTML files"
        },
        "Pickle (pandas format)": {
            "extension": ".pkl",
            "method": "to_pickle",
            "kwargs": {},
            "description": "Pickle files"
        }
    }

    WRITERS: ClassVar[dict[str, Callable[[pd.DataFrame, str], None]]] = {
        "to_json": write_json_records,
        "to_excel": write_excel,
        "to_html": write_html,
    }

    def __init__(self, app_context: AppContext, dataset_id: str):
        super().__init__()
        self.app_context = app_context
        self.app_state: AppState = app_context.get_app_state()
        self.ui_controller: UIController = app_context.get_ui_controller()
        self.task_scheduler: TaskScheduler = app_context.get_task_scheduler()
        
        self.dataset_id = dataset_id
        
        # Export details
        self.export_path = None
        self.export_format = None
        self.project = None
        self.dataset = None
        
        # Task state
        self.is_exporting = False

    @override
    def marks_project_modified(self) -> bool:
        """Only writes an external file; the project itself is never
        mutated."""
        return False

    @override
    def execute(self) -> CommandResult:
        """Execute the export dataset command."""
        try:
            self.logger.info(f"Executing ExportDatasetCommand for dataset {self.dataset_id}")
            
            if not self.app_state.has_project:
                self.logger.warning("ExportDatasetCommand.execute: no project is currently loaded")
                self.ui_controller.show_warning_message(
                    "Export Dataset",
                    "Please open or create a project first."
                )
                return CommandResult.FAILURE

            self.project = get_current_project(self.app_context)
            if not self.project:
                self.logger.warning("ExportDatasetCommand.execute: has_project is True but current_project is None")
                return CommandResult.FAILURE

            # Find the dataset
            found_item = self.project.find_item(self.dataset_id)
            if not found_item:
                self.logger.warning(
                    "ExportDatasetCommand.execute: dataset '%s' not found", self.dataset_id,
                )
                self.ui_controller.show_error_message(
                    "Export Dataset",
                    f"Dataset with ID '{self.dataset_id}' not found."
                )
                return CommandResult.FAILURE

            if not isinstance(found_item, Dataset):
                self.logger.warning(
                    "ExportDatasetCommand.execute: item '%s' is not a Dataset (got %s)",
                    self.dataset_id, type(found_item).__name__,
                )
                self.ui_controller.show_error_message(
                    "Export Dataset",
                    "Selected item is not a dataset."
                )
                return CommandResult.FAILURE

            self.dataset = found_item

            # Validate dataset has data
            if self.dataset.data is None or self.dataset.data.empty:
                self.logger.warning(
                    "ExportDatasetCommand.execute: dataset '%s' has no data (empty dataset)", self.dataset_id,
                )
                self.ui_controller.show_warning_message(
                    "Export Dataset",
                    "Cannot export empty dataset."
                )
                return CommandResult.FAILURE

            # Get export path and format from user using UIController
            export_result = self.ui_controller.show_export_dataset_dialog(self.dataset.name)
            if not export_result:
                return CommandResult.FAILURE  # User cancelled
                
            self.export_path, self.export_format = export_result
            
            # Perform the export using task scheduler
            self.is_exporting = True
            
            # Show progress dialog or status
            self.ui_controller.show_info_message(
                "Export Starting", 
                f"Starting export of dataset '{self.dataset.name}' to:\n{self.export_path}"
            )
            
            # Run export in background thread
            self.task_scheduler.run_task(
                task=self._export_data_task,
                task_arguments={},
                on_result=self._on_export_result,
                on_error=self._on_export_error,
                on_finished=self._on_export_finished,
                on_progress=self._on_export_progress
            )
            
            return CommandResult.SUCCESS  # Command initiated successfully
            
        except Exception as e:
            self.logger.exception("Failed to export dataset")
            self.ui_controller.show_error_message("Export Dataset Error", "Couldn't export the dataset.", error=e)
            return CommandResult.FAILURE



    def _export_data_task(self, progress_callback: Callable[[float], None], **kwargs) -> dict:
        """
        Export task function to be run in a background thread.
        Returns a dictionary with success status and any error message.
        
        Args:
            progress_callback: Optional callback for progress updates
            
        Returns:
            dict: {'success': bool, 'error': str or None, 'path': str or None}
        """
        self.logger.debug("Starting data export task")
        try:
            if progress_callback:
                progress_callback(0.1)  # Starting export
                
            if not self.export_format or self.export_format not in self.SUPPORTED_FORMATS:
                error_msg = f"Unsupported export format: {self.export_format}"
                self.logger.error(error_msg)
                return {
                    "success": False,
                    "error": error_msg,
                    "error_description": describe_failure("PandaPlot cannot export to this file format."),
                    "path": None,
                }
            
            if not self.dataset or self.dataset.data is None or not self.export_path:
                return {
                    "success": False,
                    "error": "Missing dataset or export path",
                    "error_description": describe_failure("There is no data or file location to export to."),
                    "path": None,
                }
                
            if progress_callback:
                progress_callback(0.2)  # Validation complete
                
            format_info = self.SUPPORTED_FORMATS[self.export_format]
            method_name = format_info["method"]
            method_kwargs = format_info.get("kwargs", {})
            
            if progress_callback:
                progress_callback(0.3)  # Format info retrieved
                
            if not hasattr(self.dataset.data, method_name):
                error_msg = f"DataFrame does not have method: {method_name}"
                self.logger.error(error_msg)
                return {
                    "success": False,
                    "error": f"Export format '{self.export_format}' is not supported in this pandas version.",
                    "error_description": describe_failure("This export format is not available in this version of PandaPlot."),
                    "path": None,
                }
            
            # A writer of our own where the pandas method changes the data.
            writer = self.WRITERS.get(method_name)
            if writer is not None:
                export_method = partial(writer, self.dataset.data)
                method_kwargs = {}
            else:
                export_method = getattr(self.dataset.data, method_name)
            
            if progress_callback:
                progress_callback(0.4)  # Export method ready
            
            # Ensure directory exists
            export_dir = os.path.dirname(self.export_path)
            if export_dir and not os.path.exists(export_dir):
                os.makedirs(export_dir)
                
            if progress_callback:
                progress_callback(0.5)  # Directory prepared
            
            # Special handling for different formats
            if method_name == "to_excel":
                # For Excel, we might need to install openpyxl
                try:
                    self._write(export_method, method_kwargs)
                except ImportError as e:
                    if "openpyxl" in str(e):
                        return {
                            "success": False,
                            "error": "Excel export requires openpyxl. Please install it with:\npip install openpyxl",
                            "error_description": describe_error(e),
                            "path": None,
                        }
                    raise
            elif method_name == "to_parquet":
                # For Parquet, we might need to install pyarrow or fastparquet
                try:
                    self._write(export_method, method_kwargs)
                except ImportError as e:
                    if any(lib in str(e) for lib in ["pyarrow", "fastparquet"]):
                        return {
                            "success": False,
                            "error": "Parquet export requires pyarrow or fastparquet. Please install with:\npip install pyarrow",
                            "error_description": describe_error(e),
                            "path": None,
                        }
                    raise
            else:
                # Standard export
                self._write(export_method, method_kwargs)
            
            if progress_callback:
                progress_callback(0.9)  # Export complete
            
            self.logger.info(f"Successfully exported dataset to {self.export_path}")
            
            if progress_callback:
                progress_callback(1.0)  # Finished
                
            return {"success": True, "error": None, "path": self.export_path}
            
        except Exception as e:
            error_msg = f"Error during data export: {e!s}"
            self.logger.exception(error_msg)
            return {"success": False, "error": error_msg, "error_description": describe_error(e), "path": None}

    def _write(self, export_method: Callable[..., Any], method_kwargs: dict[str, Any]) -> None:
        """Run the export so that a failure leaves an existing file as it was."""
        assert self.export_path is not None
        with replace_on_success(self.export_path) as temp_path:
            export_method(temp_path, **method_kwargs)

    def _on_export_result(self, result: dict):
        """Handle successful completion of export task."""
        try:
            self.is_exporting = False
            
            if result.get("success", False):
                dataset_name = self.dataset.name if self.dataset else "Unknown"
                self.ui_controller.show_info_message(
                    "Export Successful", 
                    f"Dataset '{dataset_name}' exported successfully to:\n{result['path']}"
                )
                self.logger.info(f"Export completed successfully: {result['path']}")
            else:
                self.logger.error("Export failed: %s", result.get("error", "Unknown export error"))
                self.ui_controller.show_error_message(
                    "Export Failed",
                    "Couldn't export the dataset.",
                    error=result.get("error_description") or describe_failure("The dataset could not be exported."),
                )
                
        except Exception as e:
            self.logger.exception("Error handling export result")
            self.ui_controller.show_error_message("Export Error", "Couldn't export the dataset.", error=e)

    def _on_export_error(self, error_info: tuple[Any, Any, str]):
        """Handle error during export task."""
        try:
            self.is_exporting = False
            error_type, error_value, error_traceback = error_info
            self.logger.error("Export task error: %s: %s", error_type.__name__, error_value)
            self.logger.error("Traceback: %s", error_traceback)

            self.ui_controller.show_error_message("Export Error", "Couldn't export the dataset.", error=error_value)
            
        except Exception:
            self.logger.exception("Error handling export error")

    def _on_export_finished(self):
        """Handle completion of export task (success or failure)."""
        try:
            self.is_exporting = False
            self.logger.info("Export task finished")
            
        except Exception:
            self.logger.exception("Error in export finished handler")

    def _on_export_progress(self, progress: float):
        """Handle progress updates from export task."""
        try:
            # You could update a progress bar here if the UI supports it
            # For now, just log the progress
            if progress <= 1.0:
                percentage = int(progress * 100)
                self.logger.debug(f"Export progress: {percentage}%")
                
        except Exception:
            self.logger.exception("Error handling export progress")

    @override
    def occupies_undo_slot(self) -> bool:
        """This command's undo() is a documented no-op (exporting to a file
        isn't meaningfully undoable), so it should never occupy an undo
        slot."""
        return False

    def undo(self) -> CommandResult:
        """
        Undo is not applicable for export operations.
        We could potentially delete the exported file, but that might be unexpected.
        """
        return CommandResult.NOOP

    def redo(self) -> CommandResult:
        """
        Redo the export operation.
        """
        if self.export_path and self.export_format and not self.is_exporting:
            # Run export in background thread again
            self.is_exporting = True
            self.task_scheduler.run_task(
                task=self._export_data_task,
                task_arguments={},
                on_result=self._on_export_result,
                on_error=self._on_export_error,
                on_finished=self._on_export_finished,
                on_progress=self._on_export_progress
            )
            return CommandResult.SUCCESS
        self.logger.warning(
            "ExportDatasetCommand.redo: cannot redo (export_path set=%s, export_format set=%s, is_exporting=%s)",
            bool(self.export_path), bool(self.export_format), self.is_exporting,
        )
        return CommandResult.FAILURE

    @override
    def cleanup(self) -> None:
        """Release the live project/dataset references held during export
        once this command is dropped from the stacks for good (see
        Command.cleanup)."""
        self.project = None
        self.dataset = None