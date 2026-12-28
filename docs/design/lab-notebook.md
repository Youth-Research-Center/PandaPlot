# Lab notebook (experiment log)

Status: design for review. Nothing here is implemented yet.

Refs [#264](https://github.com/Youth-Research-Center/PandaPlot/issues/264).
Related: [#615](https://github.com/Youth-Research-Center/PandaPlot/issues/615)
(links from notes to project items, in progress),
[#265](https://github.com/Youth-Research-Center/PandaPlot/issues/265) (labels and tags,
the "#TBD" in the #264 body), [#522](https://github.com/Youth-Research-Center/PandaPlot/issues/522)
(notes as a project report), [#521](https://github.com/Youth-Research-Center/PandaPlot/issues/521)
(images and video as experiment data), [#269](https://github.com/Youth-Research-Center/PandaPlot/issues/269)
(pluggable exporters).

Code references are to `main` at `fdd95e52` (December 2026).

## Summary and recommendation

Add a new project item type, **`LabNotebook`**, shown to users as "Lab notebook". A notebook is a
plain `Item` that holds an ordered list of **entries** as nested value data, the same way `Sketch`
holds layers. It is not a mode of `Note` and not a folder of note-like items.

- **Entry:** a stable id, a title, the date and time the work happened (`occurred_at`, editable),
  system `created_at`/`modified_at` timestamps with a UTC offset, and a list of **sections**
  (heading plus Markdown body). New entries start from a template such as Aim, Hypothesis,
  Materials and method, Observations, Results, Conclusion, with a guiding prompt in each empty section.
- **References:** entry text uses #615's links (`[Name](pandaplot://item/<item_id>)`) unchanged. A later
  phase adds a structured "Linked items" list per entry and backlinks. Fit results are recorded as a
  frozen summary plus a link to the chart, because fits have no stable id today.
- **Browsing:** the notebook tab shows entries in chronological order (newest or oldest first, grouped by
  month) beside an editor for the selected entry, plus a "Read" view of the whole notebook, which is also
  what PDF export prints. Search, filters and a timeline across notebooks come in a later phase.
- **Tags:** none in the first version. Tags are #265's job; entry-level tags follow once #265 lands.
- **Undo:** three entry commands (add, update, delete) that look up the notebook by id on every call and
  replay stored values on redo.
- **Persistence:** one JSON file per notebook, like sketches, with a `schema_version` bump because older
  builds cannot load the new type.

The first version (phases 1a to 1c below) is useful on its own: a student can keep dated, structured
entries for an experiment, link the datasets and charts they made (once #615 is merged), and hand in a PDF.

## Goals and non-goals

Goals:

- Structured, dated entries rather than one free-form note.
- Scaffolding that teaches the shape of a lab record (aim, hypothesis, method, observations, results,
  conclusion) without forcing it.
- Links from entries to datasets, charts and other items that survive renames and moves.
- Chronological browsing within a notebook; search and cross-notebook browsing later.
- Export to PDF for handing in; Markdown later.
- Full undo/redo and a persisted format that round-trips through the real storage path.

Non-goals:

- A tamper-proof audit trail or regulatory compliance (GLP, electronic signatures). Project files are
  editable ZIPs; "finalize" in phase 4 is a habit-forming cue, not a security feature.
- Multi-user editing, comments, grading or reminders.
- A WYSIWYG editor. Entries use the same Markdown and LaTeX as notes.
- Live-updating fit results inside entries.
- Replacing Notes or the project notes field (#597).

## User scenarios

**Student.** Maja opens her pendulum project and chooses Data > New Lab Notebook. She clicks
New entry, picks the Experiment template, and gets an entry dated now with six empty sections, each
with a prompt ("What do you expect to happen, and why?"). She writes her hypothesis before measuring.
After importing her timings she types `[[` in Observations and links the "Pendulum timings" dataset.
She fits a model in the Fit panel and chooses Record in notebook: the model, parameters with
uncertainties and R² are appended to Results with a link to the chart. Next lesson she adds a
second entry. At the end she exports the notebook to PDF and hands it in.

**Teacher.** Mr. Horvat prepares an example project whose notebook has a custom template "Lab 3:
Pendulum" with his own prompts (phase 4). Students open it as a copy from the examples browser
(#34). When he opens a student's project, the Read view shows the entries in order with "edited"
markers, and finalized entries with dated amendments (phase 4) show what changed after the fact.

## Answers to the open questions

### 1. A new item type, or a template or mode on top of notes?

Three options were considered.

| | A. `LabNotebook` item, entries as nested values (recommended) | B. Note with a template or mode | C. Notebook collection of entry items |
|---|---|---|---|
| New item types | 1 | 0 (a flag in `Note.metadata`) | 2 (`ItemCollection` subclass and entry `Item`) |
| `schema_version` bump | Yes, once | No; older builds open it as a plain note | Yes |
| Structure guaranteed | Yes | No: entries are a Markdown convention users can break | Yes |
| Timestamps | Typed, aware, system-set | Heading text, editable and unparsed | `Item.created_at` (naive local time) or new fields |
| Chronological view | Sort stored entries | Parse headings | Sort children |
| Editor reuse | Renderer, preview, PDF helpers; new entry list and section form | Whole `NoteEditorWidget` plus an "Insert entry" action | `NoteEditorWidget` per entry, plus a collection tab |
| Links to one entry (#615) | Needs a URL fragment (see question 3) | Heading anchors, fragile | Free, an entry is an item |
| Entry tags (#265) | Needs an extension | Not possible | Free |
| Search | Extend the note search service | Free | Free only if the entry subclasses `Note` |
| Undo | 3 new commands | Existing `EditNoteCommand` | Generic item commands plus an entry edit command |
| Main risk | New commands must avoid the Commands pitfalls | Users delete or reorder headings; nothing is really structured | Entries can be moved out of their notebook |

**Recommendation: A.**

- B is cheap but does not meet the issue's ask ("structured entries ... rather than free-form notes"):
  dates, sections and links would be text conventions that a stray edit breaks, and the timeline and
  completeness features would have to parse Markdown.
- C reuses the most infrastructure, but entries would become project-tree items. Every generic path
  would then see them. `Folder` and the root accept any item (`ItemCollection.accepts_item()` returns
  `True`), so drag and drop and `MoveItemCommand` would let a user move an entry into a folder, and
  nothing in `Project.add_item()` can say "this item must stay in its parent". A 40-session notebook would
  also add 40 tree nodes. Galleries show the gap today: `ImageGallery.accepts_item()` controls what goes
  in, but nothing stops an `Image` being dragged out of its gallery into a folder.
- A matches the precedent the codebase already set for `Sketch` (`docs/arch/02-project-model.md`:
  "Layers and elements are value data of the sketch, not project-tree items, so `Sketch` is a plain
  `Item` rather than an `ItemCollection`") and the maintainer triage comment on #264. What C would give
  for free (entry links, entry tags) is small and can be added to A in later phases.

Do not subclass `Note`. `search_panel.py`, `NoteFinder` and the note artefact helpers all use
`isinstance(item, Note)` and read `content`, which a notebook would not have.

The reusable part of B, the section templates, lives in a small service (below), so notes could later
offer "Insert lab report scaffold" if #522 wants it.

### 2. What structure should an entry have?

```
LabNotebook(Item)
└── entries: list[NotebookEntry]      # storage order = insertion order; views sort

NotebookEntry  (frozen dataclass)
├── id: str                           # uuid4, minted once, never re-minted on redo
├── title: str                        # "" shows as "Untitled entry"
├── occurred_at: str                  # when the work happened; defaults to created_at; user-editable
├── created_at: str                   # set once by AddNotebookEntryCommand
├── modified_at: str                  # set by UpdateNotebookEntryCommand
└── sections: tuple[EntrySection, ...]

EntrySection  (frozen dataclass)
├── id: str
├── key: str | None                   # built-in template section ("aim", "hypothesis", ...) or None
├── heading: str                      # user-visible, editable
└── body: str                         # Markdown + LaTeX, same renderer as notes
```

Frozen dataclasses with tuples (per the Models pitfalls) make undo simple: an entry value never
changes in place, so a command can keep "before" and "after" values and swap them by id.

**Sections, not one body per entry.** The triage comment on #264 suggested one Markdown body per entry
for v1. This spec recommends sections because they carry the educational value: a prompt per empty
section, a completeness hint ("4 of 6 sections written", computed, not stored), section-level search
hits, and consistent headings in export. Sections can be added, renamed, reordered and removed, so a
student is never locked into the template. The cost is a form of section editors instead of one text
box (see the UI sketch). If maintainers prefer one body, the model keeps working with a single section.

**Templates.** Built-in templates live in `pandaplot/services/lab_notebook/templates.py` as frozen
dataclasses (`EntryTemplate(key, display_name, sections)`, `SectionTemplate(key, heading, prompt)`):

| Template | Sections |
|---|---|
| Experiment | Aim, Hypothesis, Materials and method, Observations, Results, Conclusion |
| Quick log | Notes |
| Blank | none (add sections as needed) |

The prompt is shown as placeholder text and as the editor's accessible description. It is looked up by
`key` and **not stored**, so prompts can be improved later without touching saved files. An unknown
`key` in a file is kept and treated as a custom section. Custom templates stored in the notebook are a
phase 4 feature for teachers.

**Timestamps and time zones.** `Item.created_at` is naive local time, marked
`# noqa: DTZ005 -- ... never compared across timezones`. Entry times *are* compared and are the record
itself, so they are stored as ISO 8601 with a UTC offset at seconds precision
(`datetime.now().astimezone().replace(microsecond=0).isoformat()`, for example
`2026-12-28T10:15:00+01:00`).

- Who sets them: commands, never widgets. `created_at` and the default `occurred_at` are set once when
  `AddNotebookEntryCommand` builds the entry; `modified_at` is set by `UpdateNotebookEntryCommand.execute()`
  and stored with the new values, so redo restores the same value instead of stamping "now".
- Ordering: sort by the `occurred_at` instant, then `created_at`, then `id`. Never sort the strings:
  offsets differ across daylight saving changes and travel.
- Display: the wall-clock time as recorded, with the offset shown only when it differs from the
  viewer's current offset. This is open question 6.
- Loading: a naive value (hand-edited file) is read as local time; an invalid or missing `occurred_at`
  falls back to `created_at`, and that to the notebook's `created_at`, with a logged warning.

**Editing past entries.** The first version allows editing any entry and shows "edited <date>" when
`modified_at` is on a later day than `created_at`. Real lab practice is append-only with dated
amendments; phase 4 adds "Finalize entry" (read-only from then on) and "Add amendment" (an append-only,
timestamped addendum). Whether students need it is open question 4.

### 3. Should entries reference other project items?

Yes, in three layers.

1. **Inline links (phase 1 if #615 has merged, otherwise phase 2).** Section bodies use #615 as is:
   `[Name](pandaplot://item/<item_id>)`, stored by id, shown with the item's current name, struck through
   when the item is deleted, working again after undo, exported as the plain name. The notebook adds no
   syntax of its own.
2. **Structured "Linked items" (phase 2).** Each entry gets
   `linked_items: tuple[LinkedItem(item_id, role)]`, with `role` one of `used` or `produced`, shown as chips
   under the entry ("Produced: Pendulum timings, Period fit"). This gives an at-a-glance record and a
   cheap backlinks query without parsing every body.
3. **Backlinks (phase 2).** A Qt-free service, for example `references_to(project, item_id)`, returns the
   notebook entries (from `linked_items` and, through #615's parser, inline links) and notes that mention
   an item. The dataset and chart tabs or the tree tooltip can show "Mentioned in". #615 lists backlinks
   as a probable follow-up; file one issue for both.

What the notebook needs from #615 beyond what it plans:

- Link rendering, click handling and the insert-link picker as reusable pieces, not methods of
  `NoteEditorWidget`, so the section editors and the notebook preview can use them.
- A tolerated fragment for entry anchors, `pandaplot://item/<notebook_id>#entry=<entry_id>`, so a note or
  report (#522) can point at one entry. It resolves through the notebook item, so renames and moves keep
  working; if the entry was deleted the link falls back to opening the notebook, with a tooltip.
- The "export as plain text name" rule as a function the notebook's PDF and Markdown export can call.

**Do not strip references on delete.** `DeleteItemCommand` cascades to every class that overrides
`Item.referenced_item_ids()` and lets it remove references (`Chart` drops series of a deleted dataset).
`LabNotebook` must not override it: links keep the id, show as broken, and work again after undo, as in
#615. Stripping would make deleting a dataset an edit of every notebook that mentions it.

**Fit results.** A fit is a `SeriesType.FIT` `DataSeries` inside a `Chart`. Its model, parameters and
statistics are on `FitStyle` (`fit_type`, `fit_params`, `fit_stats`), and `DataSeries` has **no stable
id** (AGENTS.md: never identify a series by list index). Options:

- **Frozen summary plus chart link (recommended).** A "Record in notebook" action on a fit appends a
  Markdown block to the chosen entry's Results section: model and equation, each parameter with its
  standard error, R², source dataset and columns by name, the time it was recorded, and a #615 link to the
  chart. It needs no new model field, renders and exports for free, and refitting later does not
  rewrite what the student recorded, which is the point of a lab notebook.
- **Live fit reference.** Needs a stable `DataSeries.id` saved with every series, preserved by every chart
  command, `snapshot_chart_state()`/`restore_chart_state()` and `retype_series()`, plus a migration and
  a schema bump. That is a large chart-model change; file it only if a live use case appears.

### 4. Tags, and the overlap with #265

#265 proposes `tags` on the base `Item`, a tag browser panel, and inline references. Once it lands, a
notebook can be tagged as a whole with no notebook-specific work. Tags on individual entries would need
either a `tags` field on `NotebookEntry` that #265's tag service can list ("Pendulum experiment > 28 Dec
entry"), or a filter within the notebook only. Recommendation: no tags in phases 1 to 3; an entry-tags
issue that depends on #265 in phase 4, starting with a filter within the notebook. #264 does not need to
wait for #265.

#265's comment proposes `[[item:<id>]]` for item references, while #615 stores
`pandaplot://item/<id>` Markdown links. #615's format should win, because it is the one being built;
#265's tag references could use `pandaplot://tag/<name>` for consistency (open question 5).

### 5. Chronological and timeline browsing

- **Within a notebook (phase 1):** the entry list, sorted by `occurred_at`, grouped by month, newest or
  oldest first (not saved in the project; a view preference). Each row shows date, time, title and the
  completeness hint. The Read view renders all entries oldest first as one document.
- **Filters within a notebook (phase 3):** text, date range, "has empty sections", and linked item
  ("entries that produced Pendulum timings").
- **Across the project (phase 3):** the Search Notes panel also searches notebook entries (see below). A
  "Timeline" panel listing entries from all notebooks by day is a separate, low-priority issue; whether it
  should also show item creation (dataset imported, chart created, from `Item.created_at`) is an open
  question, and those timestamps are naive local time.

**Search integration.** `search_notes()` already accepts any objects with `id`, `name` and `content`, but
`SearchPanel.run_search()` collects only `Note` items and `NOTE_REVEAL_MATCH` carries a `note_id` and a
line. Notebook search needs one searchable document per section (name "Notebook > Entry > Section"), results
grouped under the notebook, and a reveal event with `notebook_id`, `entry_id`, `section_id`, line and
offsets. A pre-existing bug must not be copied: `NoteEditorWidget.on_reveal_match_event()` adds Python
string offsets to `QTextBlock.position()`, which counts UTF-16 code units. With an emoji earlier on the
line, searching "period" in `😀 measured period here` selects `" perio"` (checked offscreen on `fdd95e52`).
The fix belongs in its own bug issue (the note artefacts dialog already has the conversion).

## Export

- **PDF (phase 1c).** `NoteEditorWidget.export_pdf()` renders with `render_body_html()` and
  `wrap_document()` (`pandaplot/services/note_render/latex_markdown_renderer.py`, Qt-free), registers gallery
  images with `register_project_image_resources()` and prints a `QTextDocument` through `QPdfWriter` (A4,
  15 mm margins). Extract that printing into one shared helper used by notes and notebooks rather than
  copying it. The notebook composes one Markdown document: notebook name, then each entry oldest first
  with its date and time, title, sections as headings, linked items as names, and links converted to plain
  names (#615's rule).
- **Markdown (phase 4, or with #269).** The same composer writes a `.md` file. Gallery images either stay
  as alt text or are exported beside the file; decide when #269 settles the exporter shape. Register as an
  item exporter if #269 has landed by then.
- **Feeding a report (#522).** "Insert entry into note" (copy the composed Markdown, or insert an entry
  anchor link) is the natural bridge from notebook to report. #522 decides the report side; the entry
  composer is the shared piece.
- **Images and video (#521).** Entries can embed gallery images with the note syntax
  (`![alt](<Gallery/photo.png>)`), because they share the note renderer and preview. A quick "Attach photo" that imports into a gallery next to the
  notebook, like the "Chart Snapshots" gallery notes use, should wait for #521's plan.

## Commands, events and persistence

### Commands (`pandaplot/commands/project/lab_notebook/`)

| Command | Execute | Undo | Redo |
|---|---|---|---|
| `CreateLabNotebookCommand` | Add an empty notebook; emit `PROJECT_ITEM_ADDED` | Remove it; emit `PROJECT_ITEM_REMOVED` | Re-add the notebook as created, at the same index |
| `AddNotebookEntryCommand` | Build the entry once (ids, `created_at`, sections from the template) and insert it | Remove by id | Re-insert the same stored value at the stored index |
| `UpdateNotebookEntryCommand` | Apply a patch (title, `occurred_at`, a section body or heading, or the whole `sections` tuple for add, remove and reorder); `NOOP` if nothing changes | Restore the old values of the patched fields only | Re-apply the stored new values, including `modified_at` |
| `DeleteNotebookEntryCommand` | Store the entry value and index; remove it | Re-insert the same value at the same index | Remove by id |

The notebook item itself is renamed, moved and deleted by the generic `RenameItemCommand`,
`MoveItemCommand` and `DeleteItemCommand`.

Rules, from the Commands pitfalls:

- Every path returns an explicit `CommandResult`. `undo()`/`redo()` look the notebook up by
  `notebook_id` in the current project every time and return `ABORTED` if the notebook or entry is gone.
  `DeleteItemCommand.undo()` restores a deep copy, so a retained `self.notebook` would edit a detached
  object (the dataset case was #666). Do not copy the sketch commands here: `RenameSketchLayerCommand`
  keeps `self.sketch` and returns `FAILURE` for a missing layer.
- Follow `CreateSketchCommand`, not `CreateNoteCommand`: lifecycle payloads carry `item_id`, `item_type`
  (`"labnotebook"`), `item_name`, `item`, `project` and `parent_id`, or an open tab is not closed on undo
  (#502). Redo re-adds the notebook as it was created, not with later edits; open PRs #785 and #832
  change the existing create commands to do this, so follow whichever lands.
- `UpdateNotebookEntryCommand` keeps old and new values of only the fields it changes, so undo does not
  overwrite a section that was committed outside the stack (a `track_undo=False` flush).
- Confirmation for deleting an entry is asked by the widget before the command is built; commands never
  open dialogs, so redo cannot re-open one.
- `display_name` gives readable undo labels (#480): "Add Notebook Entry", "Edit Notebook Entry",
  "Change Entry Date", "Delete Notebook Entry".
- "Record in notebook" (phase 2) is an `UpdateNotebookEntryCommand`, or a `CompositeCommand` with
  `AddNotebookEntryCommand` for "new entry". If the target entry has uncommitted text in an open tab, the
  tab is flushed first.
- Tests: execute, undo and redo for each command; `NOOP`; `ABORTED` after the notebook is deleted;
  delete the notebook, undo the delete, then undo an earlier entry edit and check the live notebook (by id)
  changed; redo keeps entry and section ids equal; events on undo and redo have the same keys as on
  execute.

### Events

Add `NotebookEvents.NOTEBOOK_CHANGED = "notebook.changed"` with a `NotebookChangedData` dataclass in
`event_data.py`: `notebook_id`, `entry_id` (or `None`) and `change` (an enum: `ENTRY_ADDED`,
`ENTRY_UPDATED`, `ENTRY_REMOVED`). Map it to itself only in `EventHierarchy.HIERARCHY_MAP`, as
`sketch.changed` does: entry edits do not change the project tree, whose reload is what
`project.changed` triggers, and `CommandExecutor` already marks the project modified. Every entry
command emits it on execute, undo and redo with the same keys.

Who must refresh:

| Subscriber | Events | Why |
|---|---|---|
| `LabNotebookTab` | `notebook.changed` for its notebook | Entry list and editor after commands, including undo/redo |
| `LabNotebookTab` | `PROJECT_ITEM_RENAMED` | Tab title for its own notebook; displayed link and chip names |
| `LabNotebookTab` | `PROJECT_ITEM_ADDED`, `PROJECT_ITEM_REMOVED`, `PROJECT_ITEM_MOVED` | Broken or restored links and chips, including items inside deleted or restored folders |
| `LabNotebookTab` | `PROJECT_LOADED`, `PROJECT_CLOSED` | Clear per-project caches; both are needed because opening or creating a project emits `PROJECT_LOADED`, not `PROJECT_CLOSED` |
| Note previews with entry-anchor links (phase 2) | `notebook.changed` | An entry anchor can break or recover |
| Backlinks views (phase 2) | `notebook.changed`, `PROJECT_ITEM_*` | Mention lists |

`TabContainer` already closes the tab on `PROJECT_ITEM_REMOVED` when the payload has `item_id`. When an
external change (undo, redo) arrives for a section the user is editing, apply it the way the note editor
handles `NOTE_CONTENT_CHANGED` today, and recheck once #852 is fixed.

### Persistence

`LabNotebookDataManager(ItemDataManager[LabNotebook])` writes the whole notebook as one JSON file, like
`SketchDataManager`, and on load runs a per-item migration stub (`migrate_lab_notebook()` in
`pandaplot/models/migrations/per_item/lab_notebook.py`) before `LabNotebook.from_dict()`. Entries are
short text, so a split like the note's `.md` plus `.json` gains nothing; Markdown export covers human
readability.

`ProjectDataManager._write_archive()` derives the type name from `item.__class__.__name__.lower()`, so the
class name becomes part of the file format: `LabNotebook` is stored as type `labnotebook` in
`items/<id>.labnotebook.json` and cannot be renamed later without a migration (open question 2).

Phase 1 shape:

```json
{
  "id": "6f1c2a0e-…",
  "name": "Pendulum experiment",
  "parent_id": null,
  "created_at": "2026-12-28T10:02:11.123456",
  "modified_at": "2026-12-28T11:40:03.000001",
  "metadata": {},
  "entries": [
    {
      "id": "b9a2…",
      "title": "Measuring the period",
      "occurred_at": "2026-12-28T10:15:00+01:00",
      "created_at": "2026-12-28T10:16:42+01:00",
      "modified_at": "2026-12-28T11:40:03+01:00",
      "sections": [
        {"id": "4d0e…", "key": "aim", "heading": "Aim", "body": "Find how the period depends on length."},
        {"id": "7a51…", "key": "observations", "heading": "Observations",
         "body": "Timings in [Pendulum timings](pandaplot://item/0c1d…). Door closed, no draught. 😀"},
        {"id": "e3c9…", "key": null, "heading": "Equipment check", "body": "Stopwatch $\\pm 0.01\\,s$."}
      ]
    }
  ]
}
```

Later phases add fields, each with the UI that sets it (AGENTS.md: no model fields nothing can set):
`linked_items` (phase 2), `templates` on the notebook, `finalized_at`, `amendments` and `tags` on
entries (phase 4).

Rules:

- `to_dict()`/`from_dict()` round-trip every field. Test through `ProjectDataManager` save and load, not
  only `to_dict()`, with emoji, LaTeX, links, several entries and an empty notebook.
- Loading is resilient: check JSON types before lookups and skip a non-dict entry or section with a
  warning instead of failing the notebook; coerce a non-string title to `""`; keep unknown section keys;
  give a duplicate entry id a new id instead of dropping the entry's content; fall back for bad timestamps
  as above. Do not use `Item.metadata` for structure; use typed fields.
- **Schema:** bump `CURRENT_SCHEMA_VERSION` (8 on `fdd95e52`; use the next number when this lands) with a
  note in `schema_version.py`, as version 6 did for sketches. An older build cannot resolve the type:
  `ProjectDataManager._load_item()` logs it, the notebook lands in `failed_item_ids`, and the next save
  would delete it. The bump makes the older build refuse the file instead. No migration function is needed.
  Each later phase that adds a persisted field bumps again, because an older build that knows notebooks
  would drop the new field on save.

### Touch points for a new item type

From the sketch integration (#360, #509) and a search for `"sketch"`:

| Area | Change |
|---|---|
| Model | `pandaplot/models/project/items/lab_notebook.py`; export from `items/__init__.py` |
| Storage | `pandaplot/storage/lab_notebook_data_manager.py`; register in `app.py` `create_project_data_manager()` |
| Migrations | Per-item stub; bump in `schema_version.py` |
| Tab | `pandaplot/gui/components/tabs/lab_notebook/`; lazy loader in `app.py` `create_tab_factory()` (`TabFactory` matches the exact type); `get_tab_data()` returns `{"type": "labnotebook", "id": ...}` |
| Project tree | `visit_lab_notebook()` in the `ItemVisitor` protocol and the `ProjectTreeBuilder` dispatch (`models/project/visitors/tree_visitor.py`) |
| Sidebar | "Add Lab Notebook" in `project_context_manager.py`; `add_lab_notebook()` and the double-click open list (`["note", "dataset", "chart", "sketch"]`) in `project_command_manager.py` |
| Main menu | Data > New Lab Notebook, next to New Note and New Sketch |
| Icon | Phosphor `notebook` (in the pinned `@phosphor-icons/core` 2.1.1) in `icon_manifest.toml`, rebuilt bundle, `"labnotebook"` in `ITEM_TYPE_ICON_NAMES` |
| Events | `NotebookEvents`, `HIERARCHY_MAP`, `NotebookChangedData`, exports in `models/events/__init__.py` |
| Unsaved edits | The tab implements `has_unsaved_changes()`/`save()` and calls `register_unsaved_changes_source()`, like `NoteTab` |
| Docs and help | A help topic in `pandaplot/services/help/content/`, `docs/USER_GUIDE.md`, `docs/arch/02`, `03`, `04`, `05`, `06`, `CHANGELOG.md` |
| Optional | A notebook count on example cards (`utils/examples.py` counts notes and charts) |

`DeleteItemCommand` builds its confirmation from the class name ("delete the labnotebook ..."), as it
already does for "imagegallery"; a display-name lookup for item types would fix both.

## UI sketch

```
┌ Pendulum experiment ────────────────────────────────────────────────────────────────────┐
│ [+ New entry ▾]  [Read]  [Export PDF]    Sort [Newest first ▾]                          │
├─────────────────────────────┬───────────────────────────────────────────────────────────┤
│ December 2026               │ Title [Measuring the period______________]   [Delete]     │
│ ┃ Mon 28 Dec, 10:15         │ Date  [28.12.2026 10:15 ▾]   Created 28 Dec, 10:16        │
│ ┃ Measuring the period      │                               Edited 28 Dec, 11:40        │
│ ┃ 4 of 6 sections           │ [Edit | Preview]                                          │
│   Fri 25 Dec, 14:00         │ Aim ─────────────────────────────────────────────────     │
│   Setting up                │   Find how the period depends on length.                  │
│   6 of 6 sections           │ Hypothesis ──────────────────────────────────────────     │
│                             │   What do you expect to happen, and why?   (prompt)       │
│ November 2026               │ Observations ────────────────────────────────────────     │
│   Thu 26 Nov, 09:00         │   Timings in Pendulum timings.   (link)                   │
│   Quick log                 │ Conclusion ──────────────────────────────────────────     │
│   1 of 1 section            │   Was your hypothesis supported?   (prompt)               │
│                             │ [+ Add section]                                           │
│                             │ Linked items (phase 2): [Pendulum timings ×] [+]          │
├─────────────────────────────┴───────────────────────────────────────────────────────────┤
│ Saved · 3 entries                                                                       │
└─────────────────────────────────────────────────────────────────────────────────────────┘
```

- A splitter between the entry list and the entry editor; the list can collapse on narrow windows.
- "New entry" picks a template from its menu; the last choice is the default.
- Section editors grow with their content inside one scroll area. Edit and Preview switch the whole
  entry; Preview uses the note renderer, so Markdown, LaTeX, gallery images and #615 links look as they
  do in notes.
- "Read" replaces both panes with the rendered notebook, the same HTML the PDF prints.
- Text is committed after a 2-second pause, on entry switch, before export and on flush, as notes do.
  The tab adds **no** Ctrl+S of its own (#850, fixed by #855).
- Reuse, do not fork: `render_body_html()`/`wrap_document()`, `NotePreviewBrowser` and
  `register_project_image_resources()` (module-level in `note_editor.py`, taking an `AppContext`), the
  shared PDF helper, and #615's link components. `NoteEditorWidget` itself is bound to one `Note` and
  `EditNoteCommand`, so it is not subclassed.
- Pickers (record-fit target, link picker) list notebooks with `disambiguated_display_options()`, since
  names are not unique.

## Accessibility and keyboard use

- **Entry list:** a model-based list; each row's accessible text reads in full, for example "28 December
  2026, 10:15. Measuring the period. 4 of 6 sections written." Up and Down move, Enter moves focus to the
  title field, Delete asks to delete the entry only while the list has focus (never while a text field
  has focus).
- **Section editors:** the heading label is the editor's buddy and accessible name; the prompt is the
  accessible description as well as the placeholder, because screen readers do not reliably read
  placeholders. `setTabChangesFocus(True)` so Tab moves between sections; Markdown indentation can be
  typed with spaces.
- **Tab order:** list, title, date, sections in order, Add section, linked items, then the toolbar. Toolbar
  buttons added with `QToolBar.addAction()` are `NoFocus` by default; make them focusable or use
  `PButton`. A tab-scoped "New entry" shortcut must not clash with the File and Edit menus.
- **Date editor:** `QDateTimeEdit` with a calendar popup, accessible name "Entry date and time", locale
  format.
- **Status:** "Saved", "Modified" and broken links use `StatusMessage` and text, not colour alone. Broken
  links follow #615 (struck through, tooltip, readable text).
- **Destructive actions:** the Delete entry icon uses `IconRole.ERROR` with `IconRole.ON_DANGER` on hover;
  confirmation dialogs call `deleteLater()` in a `finally`; `PButton` in dialogs uses
  `setAutoDefault(False)` unless Enter should trigger it.
- **Sizing and contrast:** heights derive from the font (interface fonts up to 36 pt); icons and focus
  rings keep 3:1 contrast in both themes.

## What makes it educational

- **Scaffolding with prompts** that teach the shape of a lab record and fade into the background once text
  is written. Sections stay editable, so the template guides rather than grades.
- **Hypothesis before results:** the Experiment template orders sections so the hypothesis is written
  before the data, and the Conclusion prompt asks whether it was supported.
- **Results with uncertainty:** "Record in notebook" writes parameters with standard errors and R², not
  bare numbers.
- **Good habits:** dated entries, visible "edited" markers, and in phase 4 finalize-and-amend instead of
  silent rewriting.
- **Traceability:** links from entries to the exact datasets and charts, and backlinks from them.
- **For teachers:** custom templates that travel with an example project (phase 4), a PDF to hand in, and
  an example project with a model notebook.

## Phased plan

```
1a model, storage, commands ─> 1b tab ─┬─> 1c PDF ─> 4d Markdown export
                                       ├─> 2a links ─> 2c backlinks         (2a and 2c also need #615)
                                       ├─> 2b record fit                    (its chart link needs #615)
                                       ├─> 3a find and filter ─> 3b timeline
                                       └─> 4a templates, 4b finalize and amend, 4c entry tags (needs #265), 4e example
```

1. **Phase 1, MVP (1a, 1b, 1c).** The notebook item, persistence, schema bump, the four commands, the tab
   with entry list, section editor, built-in templates and Read view, tree, menu, icon and help, and PDF
   export. Inline links if #615 has merged. 1a and 1b can be reviewed as stacked PRs and land together, as
   the sketch model and tab did (#360, #509), so no model ships without the UI that sets it.
2. **Phase 2, links and results.** Structured linked items, entry-anchor links, "Record in notebook" for
   fits, backlinks.
3. **Phase 3, find and filter.** Filters within a notebook, notebook entries in Search Notes (with the
   UTF-16 reveal fix), then an optional timeline across notebooks.
4. **Phase 4, teaching features.** Custom templates in the notebook, finalize and amendments, entry tags
   after #265, Markdown export, an example project.

## Proposed follow-up issues

Not filed. Suggested labels follow the repo's scheme; all get `enhancement` and `area: notes`.

| # | Title | Scope and acceptance sketch | Labels | Depends on |
|---|---|---|---|---|
| 1a | Lab notebook item: model, persistence and entry commands | `LabNotebook`, `NotebookEntry`, `EntrySection`; data manager and registration; migration stub and schema bump; create, add, update and delete commands. Round-trip through `ProjectDataManager`; undo and redo for every command including `ABORTED` after delete and restore; ids stable on redo; resilient loading tests. | `effort: m`, `priority: low` | none |
| 1b | Lab notebook tab: chronological entry list and section editor | Tab, entry list (sort, month groups, completeness), title and date fields, section editors with template prompts, Edit/Preview, Read view, debounced commit and unsaved-changes source, tree, menu, icon, help topic. GUI tests with real `EventBus` undo/redo events; an e2e test creating a notebook, adding an entry, saving and reopening. | `effort: l`, `priority: low` | 1a |
| 1c | Export a lab notebook to PDF | Extract the PDF printing from `NoteEditorWidget.export_pdf()` into a shared helper; compose the notebook oldest first; links as plain names. Test that the note export is unchanged and the notebook PDF contains every entry heading. | `effort: s`, `priority: low` | 1b |
| 2a | Link notebook entries to datasets, charts and other items | #615 links in section editors (if not in 1b); `linked_items` with roles and chips; entry-anchor fragment; broken and restored states on delete and undo; schema bump. | `effort: m`, `priority: low` | 1b, #615 |
| 2b | Record a fit result in a notebook entry | "Record in notebook" from the Fit panel or chart: frozen Markdown summary (model, equation, parameters with errors, R², source names, time) plus a chart link; target picker with disambiguated names; undoable. | `effort: s`, `priority: low` | 1b, #615 for the chart link |
| 2c | Show which notebook entries and notes mention an item | Qt-free `references_to()` over linked items and inline links; "Mentioned in" on dataset and chart; refresh on all lifecycle events. Merge with #615's backlinks follow-up if it is filed. | `effort: m`, `priority: low` | 2a, #615 |
| 3a | Find and filter lab notebook entries | Filters within a notebook (text, date range, empty sections, linked item); Search Notes includes notebook sections and reveals the match in the right entry and section with UTF-16 offsets. | `effort: m`, `priority: low` | 1b |
| 3b | Timeline of entries across notebooks | Sidebar panel listing entries from all notebooks by day; decide on item creation events. | `effort: m`, `priority: low` | 1b, 3a |
| 4a | Custom entry templates for lab notebooks | Teacher-defined templates (sections and prompts) stored in the notebook and travelling with the project; schema bump. | `effort: m`, `priority: low` | 1b |
| 4b | Finalize notebook entries and add dated amendments | Read-only finalized entries; append-only amendments with timestamps; rendered and exported; schema bump. Needs open question 4 answered. | `effort: m`, `priority: low` | 1b |
| 4c | Tags on lab notebook entries | Entry tags with #265's rules, filter within the notebook, listing in #265's tag browser; schema bump. | `effort: s`, `priority: low` | #265, 1b |
| 4d | Export a lab notebook to Markdown | Reuse the 1c composer; images as alt text or exported beside the file; register with #269 if available. | `effort: s`, `priority: low` | 1c (#269 optional) |
| 4e | Example project with a filled-in lab notebook | Add a model notebook to an existing example (for example the damped pendulum) showing good practice. | `effort: s`, `priority: low`, `good first issue` | 1b, 2a |

Pre-existing bug found while writing this, to file separately: the search reveal selects the wrong text
when a line contains a character outside the Basic Multilingual Plane (see question 5).

## Open questions for maintainers

1. **Item type:** confirm option A (a plain `Item` with nested entries) over B (note mode) and C (a
   collection of entry items).
2. **Name:** the class name is frozen into the file format. `LabNotebook` (`labnotebook`) as proposed, or
   `ExperimentLog` (`experimentlog`) as in the triage comment? The UI label "Lab notebook" is independent.
3. **Sections or one body per entry:** this spec recommends sections; the triage comment recommended one
   body for v1.
4. **Editing policy:** is free editing with an "edited" marker enough, or should finalize and amendments
   (4b) come earlier, or not at all?
5. **Links and tags:** confirm #615's `pandaplot://item/<id>` format for all item links (superseding
   `[[item:<id>]]` in #265's comment), the `#entry=<id>` fragment, and that #264 does not wait for #265.
6. **Time display:** show entry times as recorded (with the offset when it differs), or converted to the
   viewer's time zone?
7. **Fit references:** confirm a frozen summary plus chart link, and no stable series ids for now.
8. **Priority:** #264 is `priority: low`. Are phases 1a to 1c worth scheduling ahead of other `area: notes`
   work such as #522?
