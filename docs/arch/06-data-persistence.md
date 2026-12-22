# Data Persistence

## File Format

Projects are stored as `.pplot` files, which are standard ZIP archives:

```
project.pplot  (ZIP)
├── project.json                # Project settings, item tree and item index
├── cover.png                   # Optional project cover image
└── items/
    ├── {id}.dataset.csv        # A dataset's values
    ├── {id}.dataset.json       # A dataset's metadata and column types
    ├── {id}.chart.json
    ├── {id}.note.md            # A note's text
    ├── {id}.note.json
    ├── {id}.folder.json
    ├── {id}.imagegallery.json
    ├── {id}.image.json         # Plus {id}.image.{ext} for an image stored in the project
    └── {id}.sketch.json
```

A save writes a temporary file next to the project and renames it over the old one only when it is complete.

## Datasets

A dataset is a CSV file plus a JSON file. CSV has no type system, so the JSON records what the text cannot say:

| Key | Content |
|-----|---------|
| `column_dtypes` | Column label (as pandas reads it from the CSV header) to dtype name |
| `column_categoricals` | Column label to the categories, their type and `ordered`, for category columns |
| `column_cells` | Column **position** to the column's cells, for columns whose CSV text is ambiguous |
| `column_ids`, `column_roles`, `column_measurement_groups`, `formula_columns` | Column identity, roles and formulas |

`column_cells` is written for `object` columns, for text or category columns containing an empty string or a NUL character, and for
timedelta and timedelta-category columns. Cells are JSON strings, numbers and booleans, with `null` for a missing value. Timedelta cells
are integer counts of the column's unit, because pandas misreads some timedelta text. Every other column is stored in the CSV only:

```json
"column_cells": {"2": [1, "a", 2.5, null, ""]}
```

Category values are stored exactly for text, numbers, booleans, datetimes, dates, timedeltas and intervals of numbers, datetimes or
timedeltas. Other categories (`Decimal`, tuples, periods, mixed types that include one of these) are stored as their text, so they load
as text categories in the same order; if two of them have the same text, the column loads as plain text. Both cases log a warning.
A column whose type cannot be recorded at all is still saved, as CSV text: it never fails the save.

A column of `object` values that JSON cannot hold exactly (dates, decimals, tuples) has no cells and loads from its CSV text.

On load, only an empty CSV field is a missing value (`NA`, `nan` and `None` are text), and floats are parsed exactly. When saved
information is missing, damaged or does not fit the CSV, the column keeps the CSV text and a warning is logged.

Files older than schema version 9 have no `column_cells` and need no migration. Their `object` columns (and the columns of files
without `column_dtypes`) get an inferred type only where that type would be written back as the same text.

Column labels are not preserved exactly: they load as strings, and pandas renames blank and duplicate labels.

## Storage Layer Classes (`storage/`)

### ProjectDataManager

Top-level coordinator for save and load operations.

```
ProjectDataManager
├── save(project, filepath)
│   ├── Open/create ZIP at filepath
│   ├── Serialize project.json (item IDs, names, hierarchy, timestamps)
│   └── For each item: delegate to ItemDataManagerFactory
└── load(filepath)
    ├── Open ZIP at filepath
    ├── Parse project.json → item hierarchy skeleton
    └── For each item: reconstruct via ItemDataManagerFactory
```

### ItemDataManagerFactory

Selects the correct per-type manager based on `item.item_type`:

| Item Type | Manager |
|-----------|---------|
| `Dataset` | `DatasetDataManager` |
| `Chart` | `ChartDataManager` |
| `Note` | `NoteDataManager` |
| `Folder` | `FolderDataManager` |
| `Sketch` | `SketchDataManager` |

### Per-Type Managers

**DatasetDataManager**
- `save(item, zip_file, path_in_zip)` → writes `{path_in_zip}.csv` and `{path_in_zip}.json` (see [Datasets](#datasets))
- `load(item_class, zip_file, path_in_zip, schema_version)` → reads both → constructs `Dataset` with its DataFrame

**ChartDataManager**
- `save(zip_file, chart)` → serializes chart JSON (type, config, series refs, fit data)
- `load(zip_file, item_meta)` → reconstructs `Chart` from JSON

**SketchDataManager**
- `save(sketch, zip_file, path_in_zip)` → writes the whole sketch (layers and elements) as one `{path_in_zip}.json`
- `load(...)` → runs `migrate_sketch()` (`models/migrations/per_item/sketch.py`) on the raw dict, then `Sketch.from_dict()`
- Sketches were added at `schema_version` 6, which also keeps older builds from opening projects that contain them

**NoteDataManager / FolderDataManager**
- Simple JSON serialization of their respective fields

## project.json Structure

```json
{
  "name": "My Project",
  "description": "",
  "example": { },
  "root": {
    "id": "root-uuid",
    "name": "My Project Root",
    "parent_id": null,
    "items": [
      {"id": "uuid", "name": "Raw Data", "parent_id": "root-uuid", "items": [
        {"id": "uuid", "name": "measurements", "parent_id": "folder-uuid"}
      ]}
    ]
  },
  "metadata": {},
  "version": "1.0",
  "schema_version": 9,
  "path": "/path/to/project.pplot",
  "item_files": {
    "uuid": {"type": "dataset", "path": "items/uuid.dataset"}
  },
  "cover_image": "cover.png"
}
```

`root` holds the hierarchy (each node also repeats the item's own fields); `item_files` gives each item's type and where it is
stored. `schema_version` is checked on load: an older file is migrated, and a newer one is rejected.

## Application Configuration

Separate from project files, user preferences are stored in:

```
~/.pandaplot/config.json
```

Managed by `ConfigManager` (`services/config/`):

| Setting | Description |
|---------|-------------|
| `theme` | `"light"` or `"dark"` |
| `window_geometry` | Saved window size and position |
| `recent_projects` | List of recently opened file paths |
| `auto_save` | Boolean — save on every command execution |

`ConfigManager` emits `ConfigEvents` on load, update, and save, so other services (e.g. `ThemeManager`) can react to configuration changes.

### Config Resilience

- A `.json.bak` backup is written before each save
- On load failure, `ConfigManager` falls back to defaults and logs the error
- Validation rules guard against corrupt or out-of-range values
