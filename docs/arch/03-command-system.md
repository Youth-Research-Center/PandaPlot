# Command System and Undo/Redo

## Overview

Every user action is implemented as a Command object. This provides:

- Uniform execution interface
- Undo/redo without ad-hoc rollback logic
- Testability independent of the GUI

## Base Command (`commands/base_command.py`)

```python
class Command(ABC):
    def __init__(self, app_context: AppContext): ...
    
    @abstractmethod
    def execute(self) -> bool: ...   # Apply the change; return True on success
    
    def undo(self): ...              # Reverse the change
    def redo(self): ...              # Re-apply (default: calls execute())
    
    @property
    def description(self) -> str: ...  # Human-readable label for UI
```

## CommandExecutor (`commands/command_executor.py`)

```
CommandExecutor
├── undo_stack: deque[Command]    # Max 10 entries
├── redo_stack: deque[Command]
├── execute_command(cmd)
│   ├── cmd.execute()
│   ├── undo_stack.append(cmd)
│   └── redo_stack.clear()
├── undo()
│   ├── cmd = undo_stack.pop()
│   ├── cmd.undo()
│   └── redo_stack.append(cmd)
├── redo()
│   ├── cmd = redo_stack.pop()
│   ├── cmd.redo()
│   └── undo_stack.append(cmd)
├── can_undo() → bool
└── can_redo() → bool
```

Every `execute()`, `undo()`, and `redo()` is expected to emit the appropriate `EventBus` events so the GUI stays in sync automatically.

### Failed undo and redo

`undo()` and `redo()` return a `CommandResult`:

- `SUCCESS`, `NOOP` and `FAILURE` move the command to the other stack.
- `ABORTED` means that nothing changed, because the command refused or because it completely rolled back a change that failed. The command stays on the stack it came from, so the user can try again, and the project is not marked as modified. Older entries cannot be undone while the top one keeps aborting.
- `CommandStateCorruptedError`, or any other exception, means that the project may be partly changed. The executor marks it as modified, drops the whole history and tells the user.

The executor shows no message for `FAILURE` and `ABORTED`, so the command has to tell the user itself.

## CompositeCommand (`commands/composite_command.py`)

Runs several commands as one undo step, all or nothing. When a sub-command fails, the composite rolls back the others:

- `execute()` then returns `FAILURE`.
- `undo()` and `redo()` return `ABORTED`, whether the sub-command returned `FAILURE` or `ABORTED` or raised, so the same undo or redo can be tried again.
- If the rollback fails too, it raises `CommandStateCorruptedError`.

A composite shows no message itself, because it cannot tell whether the sub-command already did. A command used in one must report its own failed undo or redo, must not return `FAILURE` after a partial change, and must bring back the item the project held rather than a stale object of its own.

## Merging commands (`Command.merge_with`)

A control such as a text field or slider executes a command with every keystroke or mouse move. To make them one undo step, the executor offers each new command to the one on top of the undo stack: if `merge_with(next_command)` returns `True`, that command now covers both and the new one is dropped. The default returns `False`.

- Merging is only tried right after the first command. Any undo, redo, other command (a save too), or cleared history in between makes the next command a step of its own.
- A merge clears the redo stack, marks the project modified and announces the changed history like any other command.
- Commands executed with `track_undo=False` are never merged.
- After a merge the executor asks `has_no_effect()`. If the merged edits cancel each other out (a letter typed and deleted again), the step is dropped, and the next command starts a new one.

`EditChartCommand` merges commands with the same `session`, which the panel's `EditSession` (`gui/components/sidebar/chart/edit_session.py`) hands out. A session ends with Enter, when the control loses the focus or the slider is released, when another control or series is edited, and whenever the panel loads the chart again.

`EditChartCommand` is the one command whose `execute()` announces less than its `undo()` and `redo()`: `CHART_UPDATED` then comes without `chart`, because the controls already show the edit. With `chart`, panels reload their controls. A chart tab redraws at once for an update with `chart`; for one without it, a chart that takes longer than `IMMEDIATE_REDRAW_SECONDS` (`chart_editor.py`) to draw waits for a pause in the edits and is redrawn once.

## Command Categories

### Project Commands (`commands/project/project/`)

| Command | Description |
|---------|-------------|
| `CreateProjectCommand` | Initializes a new empty project |
| `NewProjectCommand` | Creates and opens a new project |
| `OpenProjectCommand` | Opens an existing `.pplot` file |
| `LoadProjectCommand` | Loads project data from disk into AppState |
| `SaveProjectCommand` | Persists current project to disk |

### Dataset Commands (`commands/project/dataset/`)

| Command | Description |
|---------|-------------|
| `ImportCsvCommand` | Reads CSV via pandas, creates Dataset |
| `ExportDatasetCommand` | Writes Dataset to CSV/Excel |
| `CreateEmptyDatasetCommand` | Creates a blank Dataset |
| `AddColumnsCommand` | Appends column(s) to DataFrame |
| `DeleteColumnsCommand` | Removes column(s) from DataFrame |
| `ChangeColumnDtypeCommand` | Casts column to a different dtype |
| `AddRowsCommand` | Appends row(s) to DataFrame |
| `DeleteRowsCommand` | Removes row(s) by index |
| `EditCommand` | Sets a single cell value |
| `EditBatchCommand` | Sets multiple cell values atomically |
| `TransformColumnCommand` | Evaluates a formula over a column |
| `AnalysisCommand` | Runs an analysis operation, stores result as new column |

### Chart Commands (`commands/project/chart/`)

| Command | Description |
|---------|-------------|
| `CreateChartFromWizardCommand` | Opens `ChartWizard` non-blocking; creates the Chart item asynchronously on the wizard's `finished(Accepted)` signal |
| `AddSeriesCommand` | Adds a DataSeries to a Chart |
| `RemoveSeriesCommand` | Removes a DataSeries from a Chart |
| `EditChartCommand` | Records one edit made in the Chart Properties panel as the chart state before and after it. The panel changes the live chart first, so `execute()` only announces the change |

### Sketch Commands (`commands/project/sketch/`)

| Command | Description |
|---------|-------------|
| `AddSketchElementCommand` | Adds a drawn element to a layer (on top, or at an index); fails on a missing or locked layer |
| `DeleteSketchElementsCommand` | Deletes elements across layers in one step; undo restores each at its original index |
| `TransformSketchElementsCommand` | Moves, resizes or rotates elements by setting geometry fields (`GEOMETRY_FIELDS` of each element type); `NOOP` if nothing changes |
| `UpdateSketchElementStyleCommand` | Sets style fields on several elements in one step; each field goes only to the elements whose type has it in `STYLE_FIELDS`. Values are checked with `STYLE_VALUE_CHECKS`; refuses unknown fields, bad values, a field none of the elements has, and locked layers; `NOOP` if nothing changes |
| `AddSketchLayerCommand` | Adds an empty layer (default: above the active layer, named "Layer N") and makes it active; undo re-activates the previous layer |
| `DeleteSketchLayerCommand` | Deletes a layer with its elements; refuses the last layer and locked layers; undo restores the same layer object at its index and the previous active layer |
| `ReorderSketchLayerCommand` | Moves a layer to another stacking index (clamped); `NOOP` if it stays put |
| `RenameSketchLayerCommand` | Renames a layer (trimmed; empty refused; duplicates allowed); `NOOP` for the same name |
| `SetSketchLayerPropertiesCommand` | Sets any of `visible`, `locked` and `opacity` (0-1) in one step; `NOOP` if nothing changes |
| `SetActiveSketchLayerCommand` | Chooses the layer to draw on. The active layer is saved, so it marks the project modified, but it takes no undo slot (`occupies_undo_slot()` is `False`) |

These take the `Sketch` itself rather than an id, so undo and redo act on the object the edit was made on and do not look the project up again. Redo re-inserts the original element and layer objects with their original ids. Each command validates everything first and changes nothing on failure, and announces a change with `SketchEvents.SKETCH_CHANGED`.

### Fit Commands

| Command | Description |
|---------|-------------|
| `ApplyFitCommand` (`commands/project/chart/`) | Runs curve fit, adds a `SeriesType.FIT` DataSeries to Chart.data_series |
| `ConvertSeriesToFitCommand` (`commands/project/chart/`) | Converts an existing DataSeries into a manually-editable `SeriesType.FIT` entry, at the same position |
| `PerformFitCommand` (`commands/project/fit/`) | Computes a fit preview for `FitPanel` on a background thread; runs through `CommandExecutor` as a non-undoable `BackgroundTaskCommand` (FitPanel's Apply uses `ApplyFitCommand`) |

A fit is removed the same way as any other series, via `RemoveSeriesCommand` -- there is no separate fit-removal command.

### Item / Folder Commands

| Command | Description |
|---------|-------------|
| `DeleteItemCommand` | Removes any item from the project |
| `RenameItemCommand` | Updates item name |
| `CreateFolderCommand` | Creates a new Folder item |

### App Commands (`commands/app/`)

| Command | Description |
|---------|-------------|
| `ExitCommand` | Prompts save-on-exit then quits |

## Example: ImportCsvCommand

```python
class ImportCsvCommand(Command):
    def __init__(self, app_context, filepath):
        super().__init__(app_context)
        self.filepath = filepath
        self.dataset_id = None

    def execute(self) -> bool:
        df = pd.read_csv(self.filepath)
        dataset = Dataset(name=Path(self.filepath).stem, dataframe=df)
        self.dataset_id = dataset.id
        self.app_state.current_project.add_item(dataset)
        self.event_bus.emit(DatasetEvents.DATASET_CREATED, {"dataset_id": dataset.id})
        return True

    def undo(self):
        self.app_state.current_project.remove_item(self.dataset_id)
        self.event_bus.emit(DatasetEvents.DATASET_DELETED, {"dataset_id": self.dataset_id})
```
