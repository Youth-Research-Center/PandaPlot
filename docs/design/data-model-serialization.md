# Data model and event serialization (#219)

Status: approved. Checked against `main` at `4562eb0` with pandas 3.0.6.

Issue #219 collects old `TODO`s about three things: saving DataFrames, rebuilding the item hierarchy, and typed event data. This spec
checks each claim against today's code, and designs fixes for the gaps that are real. Two of them already have their own issues with
reproductions: #643 (text columns change on save and reload) and #502 (undoing a creation leaves the tab open).

The work is two independent PRs:

- **PR A, dataset storage.** `Closes #643`, `Refs #219`.
- **PR B, item lifecycle events and stale TODOs.** `Closes #502`, `Closes #219` if PR A has merged (otherwise `Refs #219`).

## 1. Current state

### Verdict on each claim

| Claim in #219 | Verdict |
|---|---|
| Dataset DataFrame serialization needs work | **Real gap, but not where the TODO points.** `Dataset.to_dict()` (`models/project/items/dataset.py:287`) is not used to save datasets; `DatasetDataManager` is, and it loses data (below). |
| Parse the root hierarchy in `Project.from_dict` (`project.py:283`) | **Already done elsewhere.** `ProjectDataManager.load()` rebuilds the tree (`storage/project_data_manager.py:219-221`, `_add_items_to_project`). Only the comment is stale. |
| Recursively search for a collection in `Project.add_item` | **Fixed in #482** (`project.py:66-76`). |
| Reconsider or remove `ItemCollection.from_dict` (`item.py:193`) | **Not worth doing.** Item classes inherit it, and `DeleteItemCommand.undo` uses `from_dict` as a fallback (`delete_item_command.py:252`). Document its limit. |
| Parse nested items in `ItemCollection.from_dict` (`item.py:203`) | **Not worth doing.** Item dicts carry no type, and the storage layer already does this. |
| Import should emit an "item created" event with a data class (`add_imported_datasets_command.py:48`) | **Real gap.** The event reaches `project.item_added` subscribers without `item_id`; undo never reaches `project.item_removed`. |
| Create event data classes (`event_types.py:16`) | **Mostly done.** Dataset operations, chart updates and series selection are typed (#483). Item added/removed is not, and that is where the bugs are. |
| Event data needs a project id (`event_data.py:34,45,96`) | **Not worth doing here.** Only one project can be open, so nothing could use it. It belongs to #210. |

The September 2026 comment on #219 also asks for `ChartStyleChangedData`. `CHART_STYLE_CHANGED` has no emitter, so the class would be dead code.

### Dataset storage defects (reproduced through `ProjectDataManager.save()` / `load()`)

`save()` writes `to_csv(index=False)` (`dataset_data_manager.py:82`). `load()` lets `pd.read_csv` guess every type (`:156`) and then casts
back to the saved dtype (`_restore_column_dtypes`, `:201`). Whatever the guess destroyed cannot be cast back.

| Before save | After load |
|---|---|
| text `"007"`, `"1.50"`, `"120"` beside a blank | `"7"`, `"1.5"`, `"120.0"` |
| text `"NA"`, `"nan"`, `"None"` | missing |
| text `""` (the default fill of a new dataset) | missing |
| a cell with only spaces, in a one-column dataset | the **row is dropped** (`skip_blank_lines`) |
| object `[1, "a", 2.5]` | `["1", "a", "2.5"]` |
| category of ints with one missing value; category of datetimes | **every cell missing** |
| category of text `"007"`, `"NA"` | missing |
| category with timezone, or date intervals with fractional seconds | dtype lost or column left as text |
| `Int64` value `2**53 + 1` beside a missing value | off by one |
| `float64` | 4,969 of 20,000 random values change in the last digit |
| dataset with no columns (`Dataset()`) | **the whole item fails to load** and is dropped |

Shipped examples are affected: the *Descriptive stats* table in `basic_statistics.pplot` holds `"120"` in its CSV and shows `"120.0"`.

### Lifecycle event defects (reproduced in a real `PandaMainWindow`)

`TabContainer` closes a tab on `PROJECT_ITEM_REMOVED` using `item_id` (`tab_container.py:764`). I created each item, opened its tab and undid:

| Command | Tab after undo | Reason |
|---|---|---|
| Create note | stays open | payload has `note_id` only (`create_note_command.py:120`) |
| New dataset, import | stay open | `DATASET_DELETED` does not reach `project.item_removed` (`event_types.py:205-213`) |
| Descriptive statistics | both tabs stay open | both reasons (`descriptive_stats_command.py:149,159`) |

By reading, `statistical_test_command.py:135` and `apply_signal_analysis_result_command.py:101` have the same defect. `apply_fit_command.py:252-264`
works around it by emitting two events. `create_folder_command.py:127` sends no `item_id` either.

The same payloads starve other subscribers. `ChartEditor` looks up `item_id` to refresh dataset names (`chart_editor.py:1814`), but
`DATASET_CREATED`, `CHART_CREATED` and the note, folder and image `ADDED` events carry no `item_id`. `MainMenu` re-checks its dataset actions on
`PROJECT_ITEM_REMOVED` (`main_menu.py:441`) and misses every undone import. The payloads are hand-built dicts in 18 command files.

## 2. Goals and non-goals

Goals:

1. A dataset made of text, numbers, booleans, datetimes and categories is equal, dtypes included, after save and load.
2. Existing project files load with fewer errors than today and never with more.
3. Every added or removed item is announced with one payload shape, on execute, undo and redo.
4. No `TODO(#219)` remains, and `docs/arch` describes the real file format and payloads.

Non-goals:

- Replacing CSV with Parquet or another format.
- Column labels. Integer labels still become strings; blank, missing and duplicate labels are still renamed by pandas. Import names headerless
  columns (`data_importer.py`, `_finalize_columns`) and rename refuses blank and duplicate names, so users should not meet this.
- Exact types for object cells that JSON cannot hold (`date`, `Decimal`, tuples). They keep today's behaviour.
- `PROJECT_ITEM_RENAMED`, `_MOVED`, `_CONTENT_CHANGED` and project events. Their payloads already carry `item_id` or `project` consistently.
- New ids on redo in `CreateEmptyDatasetCommand`, `DescriptiveStatsCommand`, `StatisticalTestCommand` (the first two reproduced: redo mints a new
  id). This is a real, separate defect: file an issue. #729 covers the same defect for image import.
- The copy of every item's dict inside `project.json` (`Project.to_dict`). It is redundant but harmless.

## 3. Design A: dataset storage

All changes are in `pandaplot/storage/dataset_data_manager.py`, plus the schema version.

### File format

The CSV does not change. The dataset's JSON file gains one key:

```json
"column_cells": {"2": [1, "a", 2.5, null, ""]}
```

It maps a column **position** (as a string) to the column's cells, for columns whose CSV text is ambiguous. `null` means missing. Always write
the key, `{}` when no column needs it. Key `column_dtypes` and `column_categoricals` by the label pandas reads from the CSV header (`str`),
not by the original label: with duplicate (`a`, `a`; `1`, `"1"`) or blank labels the two differ, and one column's dtype replaced another's
(text `"007"` beside a second integer column of the same label loaded as `7`).

A column needs `column_cells` when any of these holds:

- its dtype is `object`;
- it is a text column (`pd.StringDtype`) containing `""` or a NUL character, or a categorical column with such a category (the CSV parser
  cuts a cell off at a NUL);
- its dtype, or its categories' dtype, is timedelta (#782). The cells are integer counts of the unit: pandas misreads nanosecond values
  and spans beyond 292 years from text. If `to_csv` cannot format such a span at all (`OutOfBoundsTimedelta`), the CSV holds the counts too.

```python
def _json_cell(value: Any) -> str | int | float | bool | None:
    """Return a cell as a JSON scalar; missing values become None. Raises TypeError for anything else."""

def _column_cells(column: pd.Series) -> list[str | int | float | bool | None] | None:
    """Return the cells of a column its CSV text cannot represent, or None when the CSV is enough."""
```

`_json_cell`: raise `TypeError` unless `pd.api.types.is_scalar(value)`; return `None` if `pd.isna(value)`; reject `np.datetime64` and `np.timedelta64` (at
nanosecond precision `.item()` returns a plain `int`); convert `np.generic` with `.item()`;
accept only values whose exact type is `str`, `int`, `float` or `bool`. If any cell raises, `_column_cells` returns `None` for the column.

### Reading

Replace the `pd.read_csv` call and the by-name restore with one function that works by position:

```python
def _read_frame(self, csv_text: str, column_dtypes: dict[str, str], column_categoricals: dict[str, dict[str, Any]],
                column_cells: dict[str, list[Any]]) -> pd.DataFrame:
```

1. If `csv_text.strip("\r\n")` is empty, return `pd.DataFrame()`. (Plain `strip()` also drops a column whose label is only spaces.)
2. Read the header: `pd.read_csv(StringIO(csv_text), nrows=0, skip_blank_lines=False).columns`.
3. Build `read_dtypes: dict[int, Any]` by position. Use `str` when the saved dtype is `"str"`, `"string"` or a nullable integer
   (`Int8`..`Int64`, `UInt8`..`UInt64`), when it is `"category"` and there is category metadata, or when the position has cells. Leave other
   columns to inference. Do not pass the nullable dtype itself: one bad cell would then fail the whole item instead of one column.
4. Read the data:

   ```python
   pd.read_csv(StringIO(csv_text), header=0, names=range(len(header)), dtype=read_dtypes,
               keep_default_na=False, na_values=[""], float_precision="round_trip", skip_blank_lines=False)
   ```

   No `index_col=False`: with it pandas silently drops extra fields of the first data row of a damaged file.
5. For a column not read as text whose saved dtype is `"object"`, `"category"` or absent, keep the inferred values only if writing them gives
   the CSV text back; otherwise keep the text. Without this, a file from a pandas 2 build (text saved as `"object"`) loads `"007"` as `7`.
6. Replace each column that has cells with `pd.Series(cells, dtype=object, index=data.index)`, with `None` turned into `NaN` (today's missing
   value). Ignore cells that are not a list of scalars or whose length differs from the row count: log a warning and keep the CSV text.
7. Cast each column to its saved dtype with the existing per-column rules, still inside a `try` with a warning. Parse datetimes with
   `format="ISO8601"`: `to_csv` formats a long column chunk by chunk, and a format inferred from the first cell then rejects the others.
   Reject the two casts that change values without raising (non-booleans to `bool`, fractions to an integer).
8. Set `data.columns = header`.

Do not keep a by-name restore beside this. Loading a 200,000 x 11 dataset takes 0.8 s instead of 0.4 s, mostly for exact floats, which is
acceptable; saving it is unchanged.

### Categories

`_restore_categorical_column` keeps matching cell text to `str(category)`, with these changes:

- Cells now arrive as text, so `1` matches `"1"` even beside a missing value. Never turn a missing cell into the text `"nan"`: apply `astype(str)` only
  to non-missing cells. A category that really is `"nan"` must survive.
- For datetime categories, compare values. Parse the cells and the categories with `pd.to_datetime(..., utc=True, format="ISO8601")`.
- Compare other categories by `categories.astype(str)` (`str(category)` turns a `float32` 0.1 into `0.10000000149011612`).
- Build the result with `pd.Categorical.from_codes(...)`. If a non-missing cell matches no category, or two categories have the same text
  (`1` and `"1"`), raise, so the column keeps its CSV text instead of losing values.
- `_restore_scalar_index` parses datetimes with `format="ISO8601"` and restores the saved unit and timezone (`utc=True`, then `tz_convert`, then `astype`).

### Category values JSON cannot hold (#782)

`date`, `Timedelta`, `Decimal`, tuple or `Period` categories made `json.dumps` fail, and with it the whole project save.

- `date` categories are stored as ISO text with subtype `"date"`; timedelta categories and timedelta interval bounds as integer counts.
- Other categories JSON cannot hold are stored as `str()` of each with subtype `"str"`, and a warning is logged. They load as text
  categories with the same order and `ordered` flag. Two categories with the same text leave the column as plain text.
- Recording one column's types is wrapped in `try`: a failure logs a warning and saves that column as CSV text only.

### Compatibility

- **Old files, new build:** no migration (the migration loops skip versions with no step). A missing `column_cells` is `{}`. The CSV of an old file already holds `"007"`, `"NA"` and `"120"`, so those columns
  come back correct without re-saving. What the CSV cannot tell (`""` against missing, types inside object columns) loads as today.
- **New files, old build:** bump `CURRENT_SCHEMA_VERSION` from 8 to 9 and add a line to the module docstring. An older build would ignore `column_cells`
  and drop it on its next save, which is the case AGENTS.md and `schema_version.py` name for a bump. Version 8 is not in a release yet (the latest,
  v0.0.1, predates it), so users see one step.
- If another branch bumps to 9 first, take the next number.
- The shipped `.pplot` examples open without regeneration, but `basic_statistics.pplot` is regenerated: the `object` columns of its test
  results hold ints and floats that the old file does not record, so it no longer equals a fresh run of its script
  (`test_bundled_project_file_is_current`).

## 4. Design B: item lifecycle events

### Data classes (`pandaplot/models/events/event_data.py`)

Import `Project` and `Item` under `TYPE_CHECKING` only.

```python
@dataclass(frozen=True, kw_only=True)
class ProjectItemData(EventData):
    """What every "item added" and "item removed" event carries."""
    project: Project
    item_id: str
    item_type: str          # type(item).__name__.lower(), e.g. "imagegallery"
    item_name: str
    parent_id: str | None   # the collection holding the item; the root's id for a top-level item

    def to_dict(self) -> dict[str, Any]: ...   # shallow

@dataclass(frozen=True, kw_only=True)
class ProjectItemAddedData(ProjectItemData):
    item: Item
    @classmethod
    def for_item(cls, project: Project, item: Item) -> Self: ...

@dataclass(frozen=True, kw_only=True)
class ProjectItemRemovedData(ProjectItemData):
    item_data: dict[str, Any] | None = None    # serialized snapshot, sent by DeleteItemCommand
    @classmethod
    def for_item(cls, project: Project, item: Item, *, item_data: dict[str, Any] | None = None) -> Self: ...

class DatasetCreatedData(ProjectItemAddedData): ...     # to_dict() adds "dataset_id" (= item_id)
class DatasetDeletedData(ProjectItemRemovedData): ...   # to_dict() adds "dataset_id"
class ChartCreatedData(ProjectItemAddedData): ...       # to_dict() adds "chart_id"; replaces the current class
```

Two traps:

- `EventData.to_dict()` uses `asdict()`, which **deep-copies** `project` and `item`. `ProjectItemData` must override it with
  `{f.name: getattr(self, f.name) for f in fields(self)}`. Leave the base method alone.
- `ItemCollection.remove_item()` sets `item.parent_id = None`. Build `ProjectItemRemovedData` **before** the removal and emit it **after**.

### Hierarchy (`event_types.py`)

Change one entry and delete the comment above it that explains the old mapping:

```python
"dataset.deleted": ["dataset.deleted", "project.item_removed", "project.changed"],
```

`dataset.created` and `chart.created` already bubble to `project.item_added`. The chart wizard keeps its `DATASET_CREATED` subscription
(`chart_wizard.py:214`), so that event and its `dataset_id` stay.

### Emitters

Each emit below becomes `X.for_item(project, item).to_dict()`. Do not change which event a command emits, except in `apply_fit_command.py`.

| File under `commands/project/` | Emits |
|---|---|
| `note/create_note_command.py`, `folder/create_folder_command.py`, `image/create_image_gallery_command.py`, `image/create_image_from_bytes_command.py`, `sketch/create_sketch_command.py` | added in execute and redo, removed in undo |
| `image/import_images_command.py`, `image/copy_images_command.py` | added and removed, per image |
| `item/delete_item_command.py` | removed for each descendant and the item (with `item_data`), added in undo |
| `chart/create_chart_command.py` | `ChartCreatedData`, removed |
| `chart/series_xy.py`, `chart/analyze_chart_series_command.py`, `dataset/analyze_measurements_command.py` | added, removed |
| `chart/apply_fit_command.py` | note added and removed; dataset created and deleted. **Delete** the extra `PROJECT_ITEM_REMOVED` for the dataset (`:257-265`) |
| `dataset/add_imported_datasets_command.py`, `create_empty_dataset_command.py`, `statistical_test_command.py`, `apply_signal_analysis_result_command.py` | dataset created and deleted |
| `dataset/descriptive_stats_command.py` | dataset created and deleted; note added and removed |

Rules:

- Drop the old type-specific keys: `note*`, `folder*`, `gallery*`, `image*`, `dataset_name`, `dataset_data`, `dataframe`, `file_path`. No subscriber needs them for
  these events. `image_id` and `gallery_id` are read only as alternatives to `item_id` or `item_type` (`image_gallery_tab.py:426,484`, `note_editor.py:1402`).
  This departs from #502, which proposed to keep them.
- Drop the `reported_folder_id` computations. `parent_id` now says where the item really is.
- When undo finds no item, emit nothing, because nothing was removed. The import, copy-image and new-dataset commands emit regardless today.
  Keep each command's return value as it is.
- Remove attributes that become unused, but keep constructor parameters (`file_path` in `AddImportedDatasetsCommand`).

### Subscribers

One change. `ImageGalleryTab._event_concerns_this_gallery` (`image_gallery_tab.py:474`) returns early on `parent_id`. Removal events now carry one, so test
`event_data.get("item_id") == self.current_gallery.id` **before** the `parent_id` test; otherwise undoing the creation of the gallery on display stops
refreshing it. Update the comment at `:177-182`, which says removal events carry no `parent_id`. Other subscribers work as they are.

### Stale TODOs and docs

- `item.py`: the `ItemCollection.from_dict` docstring says that it restores the collection's own fields only, ignores `data["items"]`, and that
  `ProjectDataManager` rebuilds the tree. `Project.from_dict` says the same.
- `dataset.py`: `to_dict` and `from_dict` say that the DataFrame is not included and that `DatasetDataManager` stores it.
- `event_data.py`: delete the three project id TODOs. Add one sentence to the module docstring: payloads carry no project id because one project is open at a time (#210).
- `event_types.py:16`: delete. `series_xy.py:131` and `tests/commands/project/chart/test_transform_chart_series_command.py:388`: drop the reference.
- `docs/arch/04-event-system.md`: correct the key table and list the added/removed payload.
- `docs/arch/06-data-persistence.md` (in PR A): it claims Parquet and HDF5. Describe `items/<id>.dataset.csv` plus `items/<id>.dataset.json`, `column_cells`, and the real `project.json`.
- `AGENTS.md`, Events: the sentence that lifecycle events may carry only `chart_id` is no longer true. Point to `for_item()` instead.

## 5. Order of implementation

PR A: failing round-trip tests; `column_cells` in `save()`; `_read_frame` with the category and datetime changes; schema version 9, with
`test_schema_version_is_8` renamed for 9 (`tests/storage/test_project_data_manager.py:210`); docs and a `### Fixed` changelog entry.

PR B: failing tab-closing test; data classes with unit tests; the hierarchy entry and the gallery check; emitters one folder at a time, updating the
tests that assert old keys; TODOs, docs and a `### Fixed` changelog entry.

## 6. Tests

PR A, in `tests/storage/test_dataset_data_manager.py`, through `ProjectDataManager.save()` and `load()` on a real file, with
`assert_frame_equal(check_exact=True)`:

- One parametrized test with a case for each row of the defect table, plus: mixed object cells with `True`, `None` and `""`; `"  "`, `"\t"` and `"a\nb"` text;
  a category with `""`, `"NA"` and a missing value; timezone and interval categories; a frame with columns and no rows; `inf`.
- A file without `column_cells` and with `schema_version` 8: `"007"` and `"NA"` load as text, and a blank is missing.
- Bad `column_cells` (wrong length, not a list) loads the CSV text and logs a warning.
- An object column of `date` values loads as today.
- Descriptive statistics and statistical test results equal the command's `to_dataframe()` after reload.
- Column ids, roles and formulas still match after reload (the existing tests stay unchanged).
- A schema version 10 file is still rejected.

PR B:

- `tests/models/events/test_item_event_data.py`: `to_dict()` keeps `project` and `item` identical (`is`); `from_dict(to_dict())` is equal for all five classes; the `dataset_id` and `chart_id` aliases.
- `tests/commands/project/test_item_lifecycle_events.py`, with a real `EventBus`, `AppState` and `Project`. Parametrize over every command in the table. Record
  `project.item_added` and `project.item_removed` through execute, undo and redo. Assert for each: exactly one event per item, `item_id`, `item_type`, `item_name`,
  a `parent_id` equal to the real container (once in a folder, once at the root), and equal key sets for execute and redo. Compare ids with the live item, not with
  the first id, because three commands mint new ids. Stub the download for image import; image import must not use the network.
- Delete and undo of a folder with children: one removal per descendant, with `item_data`.
- `tests/e2e/`: create a note, a dataset, an import, and descriptive statistics with a report; open the tabs, undo, and assert that they close. Assert that the
  dataset menu actions are disabled after undoing the only import.
- Gallery tab: undoing the creation of the displayed gallery still refreshes it.
- `test_apply_fit_command.py:360` asserts two emits on a mock. Rewrite it on a real bus so that it checks one `project.item_removed` per item.

## 7. Acceptance criteria

- [ ] Every row of the storage defect table round-trips, and #643's criteria hold.
- [ ] All six example projects open with no failed items.
- [ ] No `PROJECT_ITEM_ADDED`, `PROJECT_ITEM_REMOVED`, `DATASET_CREATED`, `DATASET_DELETED` or `CHART_CREATED` emit in `pandaplot/` builds a dict by hand.
- [ ] Undoing a creation closes the item's tab for every command in the table.
- [ ] `git grep "TODO(#219)"` finds nothing.
- [ ] `ruff check`, the full suite and the startup tests pass; `ty check` shows no new diagnostics in the changed files.

## 8. Risks

- **Loaded values change.** Floats differ from today's load in the last digit because they are now exact. Tests that compare rendered output exactly may move.
- **Text that looked numeric stays text.** A chart on a text column that an old build happened to reload as `"120.0"` now sees `"120"`. Both are text, so the dtype does not change.
- **File size.** `column_cells` repeats the cells of object columns and of text columns with empty cells. The archive is compressed, and other columns pay nothing.
- **Overlap.** #729 to #731 plan to rewrite image import. PR B changes only its emits, so whichever lands second has a small conflict.

## 9. Questions for the maintainer

1. **Schema bump to 9?** Recommended: yes, as the project's own rule asks. Without it, older builds could open new files, but would lose the new information on save.
2. **Drop the type-specific payload keys?** Recommended: yes. #502 suggested keeping them, but nothing reads them. Keep them only if external extensions rely on them.
