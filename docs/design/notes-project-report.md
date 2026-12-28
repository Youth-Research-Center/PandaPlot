# Notes as a Project Report

Investigation for [#522](https://github.com/Youth-Research-Center/PandaPlot/issues/522): how far the notes subsystem gets toward a project-level write-up of methods and results, what is missing, and what to build next. Status: proposal, for maintainers and contributors to agree on before the follow-up issues are filed.

Related: #343 and #383 (chart and table snapshots in notes), #615 (links from notes to project items), #269 (exporter architecture), #527 and #523 (live chart embeds). The lab notebook (#264) and images or video as experiment data (#521) are investigated separately and only touched on here.

---

## 1. Summary and recommendation

A student can already write a usable report in a single note: Markdown headings, LaTeX equations, gallery images, chart snapshots at a chosen DPI, tables copied from datasets, and a PDF export with page numbers. What is missing is what makes it a *report*: numbered, captioned and cross-referenced figures and tables, page breaks, a predictable printed figure size, formatted table numbers, a warning when a snapshot no longer matches its chart, and a way to combine several notes into one document.

Key findings:

- **The PDF path is better than it looks.** Images are embedded at full resolution, so the snapshot DPI really controls print quality. Qt already numbers pages and honours `page-break-before`. Qt can write ODT with equations and images embedded, without a new dependency.
- **Figures print at a size that depends on the platform.** The same `=500x` image comes out 133 mm wide with a logical DPI of 96 (measured offscreen; Windows and Linux report 96 at 100 % scaling) and 161 mm on macOS (logical DPI 72). A default chart is 20 cm wide, so by calculation its text prints at two thirds to four fifths of its nominal size.
- **Embeds are copies.** Chart snapshots are images that are refreshed by hand, one at a time, and nothing says they are out of date. Tables are Markdown text with `str(value)` formatting and no link back to their dataset.
- **There is no structure above a single note.** A folder keeps its notes in the order they were created, and the tree cannot reorder them. The bundled pendulum example already splits its write-up into "Pendulum Theory", "Simulation Methodology" and "Simulation Results" notes, so the multi-note shape is real.
- **Cheap building blocks exist.** Python-Markdown ships `footnotes`, `toc` and `attr_list`, which are not enabled yet. #615 brings an item link syntax that cross-references can reuse.

**Recommendation.** Do not build a new editor or a "report" item type now. Improve the note, then the folder of notes, in this order:

1. Fix and extend the existing PDF path: consistent figure size, page breaks (cheap, one bug).
2. Make a note easy to start and fill: a report template, table number formatting, footnotes (cheap, independent).
3. Captions with automatic numbering, then staleness checks and "refresh all" for snapshots (medium).
4. Cross-references on top of #615 links, reordering in the tree, then exporting a folder of notes as one report, and ODT, HTML and Markdown export (larger, later).

Keep chart snapshots static. Defer live embeds (#527), a bibliography manager, DOCX and a WYSIWYG editor (see 4.11).

---

## 2. What a project report needs

For a school or first-year university lab report, a "project report" usually means:

| Need | Typical expectation |
|---|---|
| Structure | Title, aim or hypothesis, method, results, discussion, conclusion, references, sometimes an appendix with raw data |
| Figures | Charts and photos with a number and a caption ("Figure 2. Angle against time"), sized to the page |
| Tables | Selected columns, sensible decimals or significant figures, a number and a caption |
| Equations | Inline and displayed; numbered equations are a nice-to-have |
| References in the text | "as shown in Figure 2", "see Table 1", "see Methods" |
| Sources | A short reference list or footnotes, not a citation manager |
| Hand-in | A PDF that prints well; often an editable file the teacher can comment on |
| Consistency | Figures that match the current data, or that are clearly frozen |

The audience matters: students need scaffolding (what goes in Methods?) more than typesetting power, and teachers need a file they can open, print and mark.

---

## 3. What notes do today

| Area | Where | What it does |
|---|---|---|
| Model | `models/project/items/note.py` (`Note`) | `name`, Markdown `content` and `tags`. `tags` are persisted but no UI sets them (see #265). `Note` does not implement `referenced_item_ids()`, so deleting an embedded image leaves a broken reference behind. |
| Storage | `storage/note_data_manager.py` (`NoteDataManager`) | `items/<id>.md` (the source) plus `items/<id>.json` (metadata) inside the project ZIP. |
| Editing | `gui/components/tabs/note/note_editor.py` (`NoteEditorWidget`) | Plain-text `QTextEdit` with Edit, Preview and Split modes and scroll sync. Edits are committed 2 s after typing stops, through the undoable `EditNoteCommand`. |
| Rendering | `services/note_render/latex_markdown_renderer.py` (`render_body_html`, `wrap_document`) | Python-Markdown with only the `tables` and `fenced_code` extensions. `$...$` and `$$...$$` are rendered by matplotlib mathtext as PNG `data:` URIs at 16x. `=WxH` sizes images (Typora style). Inline CSS made for Qt's limited HTML support. Shared with the project details dialog and the examples browser. |
| Images | `insert_image_from_picker`, `NoteImagePickerDialog`, `register_project_image_resources`, `NotePreviewBrowser` | Inserts `![name](image-id)` by id, capped at 500 px wide. Resolved by id or gallery path. External images (URL or file path) are fetched synchronously on the GUI thread the first time they render (`load_qimage_for_item`). |
| Charts | `_insert_chart_snapshot`, `dispatch_headless_chart_render`, `NoteChartPickerDialog` | Renders the chart once in the background into a PNG `Image` in a "Chart Snapshots" gallery next to the note (`Image.source_chart_id`, `note_id`, `render_dpi`), and inserts `![name](id =500x)`. The DPI is 30 to 600, with presets from 72 to 600. Insertion is one undo step (`CompositeCommand`). |
| Snapshot refresh | `refresh_chart_snapshot`, `NoteArtefactsDialog` | Per snapshot, from the Artefacts dialog: Refresh, DPI..., Delete. It is undoable (`EditImageCommand`), and a render is dropped if the image changed meanwhile. A badge flags unused or broken references. There is no "out of date" state and no "refresh all". |
| Tables | `insert_table_from_picker`, `NoteTablePickerDialog` (`dataset_to_markdown_table`) | Copies a dataset into a Markdown table (row limit 20 by default, up to 1000), or inserts a blank table. Cells are `str(value)`, every column is included, and no link back to the dataset is kept. |
| PDF export | `NoteEditorWidget.export_pdf` | `QTextDocument` plus `QPdfWriter`, A4 only, 15 mm margins, black on white. No title, the source only. Runs on the GUI thread. |
| Search | `services/note_search/note_search_service.py` | Searches note titles and content, with regex, whole-word and case options. Reveals a match in the editor. |
| Project notes | `Project.description`, `gui/dialogs/project/project_details_dialog.py` | "About this project", Markdown with a preview in a dialog. The preview is a plain `QTextBrowser` with no gallery resolution, so from the code, image references would not show there (not tried). |
| Organisation | `ItemCollection.add_item`, `ProjectTreeWidget.dropEvent` | Notes live in folders. Order within a folder is saved in `project.json`, but new items are appended and a drop inside the same folder is ignored, so the order is creation order. |
| Generated notes | `ApplyFitCommand`, `DescriptiveStatsCommand` | A fit adds a "<fit> Fit Report" note, and descriptive statistics optionally add a report note. These are ready-made results paragraphs. |
| Help | `services/help/content/` | No notes topic. The charts topic explains Insert Chart. |

### Checked by running Qt

These were checked with a throwaway script making the same `QTextDocument` and `QPdfWriter` calls as `export_pdf`, on PySide6 6.11 and Python-Markdown 3.11 (offscreen, and native macOS for the size check):

- A 3000 x 2000 image shown at `width="500"` is embedded in the PDF at 3000 x 2000. `QPdfWriter` defaults to 1200 DPI.
- Each page ends with its page number; `QTextDocument.print_` adds it because the document is not paginated.
- `<p style="page-break-before: always">` starts a new page.
- A `width="500"` image is 133 mm wide offscreen (logical DPI 96) and 161 mm on macOS (logical DPI 72). The A4 text width is 180 mm.
- `QTextDocumentWriter` supports `HTML`, `ODF`, `markdown` and `plaintext`. The ODT written from a rendered note held three pictures: two equations and one gallery image. Qt's HTML output kept the equation `data:` URIs, but left the gallery image as a bare id, so it is not self-contained. Qt's Markdown output turned equations into base64 images, so it is no use for exporting Markdown.
- Python-Markdown's `footnotes`, `toc`, `attr_list`, `md_in_html`, `def_list` and `abbr` extensions load without new dependencies.

Not verified: how Qt renders `<figure>` and `<figcaption>` beyond plain blocks, whether internal `#anchor` links become clickable links in the PDF, and percentage image widths in Qt rich text.

---

## 4. Gaps and options

### 4.1 Document structure

A report is either one long note or an ordered set of section notes.

| Option | For | Against |
|---|---|---|
| A. One long note (today) | Nothing to build. One file, one export. | Long notes are hard to navigate in a plain-text editor, and sections cannot be reused or rearranged. |
| B. A folder of notes is the report, in tree order | Matches how the examples are written. The order is already persisted, so no migration. Numbering and export can span the folder. | Needs reordering in the tree. A note belongs to only one report. |
| C. A new "Report" item holding an ordered list of note ids | A note can be in several reports. The order is independent of the tree. | New model, storage, picker and undo. Delete cascades through `referenced_item_ids()`, plus a migration and a schema bump. |

**Recommendation:** keep A working well (page breaks, captions, export), then add B: reorder items in the tree (useful on its own) and "Export folder as report". Revisit C only if users ask for several reports built from the same notes. "About this project" stays a short abstract. It could provide the title page of an exported report.

### 4.2 Figures: captions, numbering and size

Today an image has alt text and an optional `=WxH` in pixels. There is no caption, number or alignment, and its printed size depends on the platform (section 3).

Caption syntax options:

- **Image title**, `![alt](id =500x "Angle against time")`. Standard Markdown that other tools understand, and alt text stays a description for accessibility. `_IMAGE_SIZE_RE` must learn to accept a title.
- **Implicit figures** (Pandoc): an image alone in a paragraph uses its alt text as the caption. No new syntax, but every existing note would suddenly show captions, and alt text doubles as the caption.
- **Attribute list**, `![alt](id){#fig-angle}`. This one is needed anyway for cross-reference labels (4.4).

**Recommendation:** the image title is the caption. Any image with a title becomes "Figure N. Title", numbered in document order by the renderer (`latex_markdown_renderer.py` stays Qt-free), and Insert Chart and Insert Image get a Caption field. For size, make a pixel mean 1/96 inch on every platform when printing, and clamp images to the text width. A default chart (20 cm) is wider than the A4 text width (18 cm), so it always prints scaled down; rendering a snapshot at the width it prints at would keep its text at the nominal size.

### 4.3 Tables

The table copy is fine as a design: the student can edit it, annotate it, and it survives every export. What hurts is the formatting (`0.30000000000000004`), the missing column choice and the missing caption.

Options: (a) keep text copies, adding decimals or significant figures, a column picker and a caption at insert time; (b) a live token such as `![[table:<dataset-id>]]` (the original #343 design), which stays current but cannot be edited and needs row caps and formatting rules in the renderer.

**Recommendation:** (a). Caption syntax: a `Table: Caption` paragraph directly above the table (Pandoc convention), rendered as "Table N. Caption". Reuse the significant-digits handling of the Descriptive Statistics panel if it can be shared. A "refresh from dataset" can come later if users ask for it.

### 4.4 Cross-references

Students write "Figure 2" by hand, and the number goes wrong whenever a figure is added. #615 adds links stored as `[Name](pandaplot://item/<item_id>)`, shown with the item's current name, struck through when broken, and exported as plain text.

**Recommendation:** build cross-references on that scheme, not a second mechanism. A caption (figure or table) or a heading gets a short label at insert time (`{#fig-3f2a}` with `attr_list`, or the slug that `toc` generates for headings). A reference is a #615 link to the note plus that label, `pandaplot://item/<note_id>#fig-3f2a`. It renders as "Figure N" or the heading text, scrolls to the target when clicked, and is struck through when the label is gone. The note id plus the label is unique across the project, so references also work across the notes of an exported folder (4.1 B), for tables (which have no item id) and for an image embedded twice. Settle the exact syntax after #615 merges.

### 4.5 Keeping charts and tables up to date

| Option | For | Against |
|---|---|---|
| A. Static snapshots (today) | A handed-in report shows what the student saw. Cheap, and safe in exports. | Silently goes stale. Refresh is one snapshot at a time. |
| B. Live by-id embeds (#527, closed) | Always current. | Renders on every preview and synchronously for PDF. Matplotlib on worker threads is unsafe (#523). Cache invalidation on every chart or dataset event. A report changes without the author noticing. |
| C. Static snapshots with a staleness check and "refresh all" | Keeps A's guarantees, and tells the author when the figures lag behind. | Needs a way to tell a snapshot is out of date. |

**Recommendation:** C. Store, with each snapshot, a hash of what it was rendered from: the chart config and style, the resolved series data, and the size defaults. Comparing that hash with the current one is cheaper than rendering, and needs no new revision counters. The Artefacts dialog then shows "out of date" and offers **Refresh all**, which renders one at a time until #523 is fixed. Export warns when figures are out of date or images are missing or external. Leave B parked on its branch.

### 4.6 Images as report content

Gallery images (photos of the setup, sketches exported as images) already embed by id and print at full resolution. Gaps: no caption (4.2); size in pixels (4.2); no side-by-side figures; external images are fetched on the GUI thread and disappear when the project moves to another machine. Side-by-side layouts need tables or a figure grid in Qt rich text: defer. Warn about external or missing images before export (4.5). Using images as measurement data belongs to #521.

### 4.7 Citations and references

Enabling Python-Markdown's `footnotes` extension is enough for school reports: `[^1]` becomes a numbered superscript, with the list at the end. It also covers "Source: ..." notes under tables. A bibliography manager (BibTeX, CSL styles) does not fit the audience: out of scope. Watch for existing notes that contain `[^...]` text, which would start rendering as footnotes.

### 4.8 Templates

A blank note gives a student no idea what belongs in Methods. Options: (a) bundled Markdown templates ("Lab report: methods and results"), offered by **Add Note** as "New note from template"; (b) user-defined templates saved from a note (needs storage outside the project, or in config); (c) "Duplicate note" (part of #213).

**Recommendation:** (a), with one or two templates. They contain headings, short guidance in Markdown comments or italic prompts, and placeholders such as "Insert your main chart here (Artefacts > Insert Chart)". `CreateNoteCommand` gains a keyword-only `content`, keeping undo and redo, and the template files ship as package data (Nuitka: explicit, not computed, imports). Templates need translating once #13 lands.

### 4.9 Export formats

| Format | Path | Assets and LaTeX | Cost |
|---|---|---|---|
| PDF (today) | `QTextDocument` + `QPdfWriter` | Images at full resolution, equations at 1600 DPI | Exists |
| ODT | `QTextDocumentWriter(..., b"odf")` on the same document | Images and equations embedded (checked) | Small, no new dependency. Opens in Word, LibreOffice and Google Docs, so teachers can comment. |
| HTML | Qt's HTML writer, or our own `wrap_document` output | Equations already `data:` URIs. Gallery images must be inlined as `data:` URIs (Qt leaves bare ids). | Small |
| Markdown bundle | Note source plus an `assets/` folder | Image ids rewritten to relative paths, #615 links to plain text, LaTeX kept as `$...$` | Medium. Not via Qt's `toMarkdown()`, which turns equations into images. |
| DOCX | `python-docx` (new dependency and a second renderer) or Pandoc (external binary) | LaTeX would need OMML or images | Large. Defer: ODT covers "editable". #106 asked for "PDF and/or Word" and only PDF landed. |

**Recommendation:** add ODT, self-contained HTML and the Markdown bundle as plain services behind the note editor's export action, written so that #269's exporter registry can register them later rather than inventing a registry here.

### 4.10 Page layout and print quality

Cheap: consistent figure scale (4.2); a page-break marker in the source (for example a line containing only `\pagebreak`) rendered as `page-break-before: always`; a title block from the note name, with author and date; page size A4 or Letter and margins, remembered in config; print preview through `QPrintPreviewDialog`, which can reuse `QTextDocument.print_`. This gives students a page view without a paginated editor. Print quality is already controlled by the snapshot DPI. A hint in the chart picker ("150 dpi or more for printing") would help.

Expensive: headers and footers beyond page numbers (`print_` draws only the number, so custom headers mean paginating ourselves), a table of contents with page numbers, widow and orphan control, and figure placement rules.

### 4.11 Editor experience

A WYSIWYG or rich-text editor (`QTextEdit` in rich mode, or a web view with a JavaScript editor) would be the largest item here. It would replace the Markdown source as the stored format, or need a lossless round trip, and would affect search, artefact parsing, undo and #615 links. Split view with scroll sync already gives immediate feedback. Defer. Smaller wins come from #544 (word wrap, font size) and from toolbar actions that insert syntax (caption, page break, reference) so students do not need to learn it.

### 4.12 Prerequisites

Long writing sessions need saving to be reliable: #850 (Ctrl+S saves nothing while a note is open) and #852 (a save misses the last two seconds of typing). The note dialogs and toolbar are being moved to the design system (#739, #740, #750), so new fields (Caption, number formatting, export options) should be built on `DialogScaffold`, or land after those migrations. #565 tracks end-to-end tests for note workflows.

### Cost overview

| Cheap (S) | Medium (M) | Large (L) |
|---|---|---|
| Consistent figure scale, page breaks | Captions with numbering | Export a folder of notes as one report |
| Report template | Snapshot staleness, refresh all | Live chart or table embeds (#527, #523), deferred |
| Table number formatting and column choice | Cross-references (after #615) | Report item type (4.1 C), deferred |
| Footnotes | Tree reordering | DOCX, bibliography manager, deferred |
| | PDF options and print preview | WYSIWYG editor, custom pagination, deferred |
| | ODT, HTML and Markdown export | |

---

## 5. Recommended plan and ordering

0. **Prerequisites (existing issues):** #850, #852. #615 is in progress and unblocks cross-references.
1. **Quick wins, independent of each other:** consistent figure scale and page breaks (F1), report template (F2), table formatting (F3), footnotes (F4).
2. **Report features in a single note:** numbered captions (F5), out-of-date snapshots and refresh all (F6), PDF options and print preview (F7).
3. **Multi-note reports and other formats:** cross-references (F8, after #615 and F5), reorder in the tree (F9), export a folder as one report (F10, after F1, F5 and F9), ODT, HTML and Markdown export (F11, after F5 so captions survive; aligned with #269).

Each user-facing step updates `docs/USER_GUIDE.md` and the in-app help. A short "Notes" help topic, which does not exist yet, should come with the first of them.

Out of this plan: live embeds (#527, #523), images and video as data (#521), item tags (#265), duplicating items (#213) and the lab notebook (#264). The notebook is a chronological record kept during the experiment, and the report is the edited write-up afterwards; a report can link to notebook entries with #615 links.

---

## 6. Proposed follow-up issues

None of these exist yet. Labels are suggestions.

**F1. Print note figures at the same size on every platform, and support page breaks**
- Labels: `bug`, `area: notes`, `effort: s`, `priority: medium`
- Problem: `=500x` prints 133 mm wide with a logical DPI of 96 and 161 mm on macOS (72), and a report cannot start a section on a new page.
- Scope: make image widths in the PDF independent of the logical DPI (1 px = 1/96 in), clamp them to the text width, and render a page-break line (syntax to be decided, for example `\pagebreak`) as `page-break-before: always` in the PDF while the preview shows a thin rule.
- Acceptance: the same note produces the same image width with 72 and 96 logical DPI (test with an injected DPI); a page break gives the expected page count (QtPdf); a page-break line inside a code block is left alone.

**F2. Start a note from a report template**
- Labels: `enhancement`, `area: notes`, `effort: s`, `priority: medium`
- Problem: a blank note gives students no structure for a methods-and-results write-up.
- Scope: one or two bundled Markdown templates, offered by **Add Note** (tree context menu and **Data > New Note**); a keyword-only `content` argument on `CreateNoteCommand`.
- Acceptance: the note is created with the template text; undo and redo, with tests; templates are packaged (wheel and Nuitka build).

**F3. Format numbers and choose columns when inserting a dataset table into a note**
- Labels: `enhancement`, `area: notes`, `effort: s`, `priority: medium`
- Problem: `str(value)` produces `0.30000000000000004`, and every column is inserted.
- Scope: in `NoteTablePickerDialog`, decimals or significant figures, a column picker, and an optional caption line (once F5 has landed). Missing values stay empty, and text cells are never reformatted.
- Acceptance: tests for float, int, NaN, the literal string "nan", and the column subset and order.

**F4. Footnotes in notes for simple references**
- Labels: `enhancement`, `area: notes`, `effort: s`, `priority: low`
- Scope: enable the `footnotes` extension in `render_body_html`, style it for Qt (preview and PDF), and make sure the artefact and image-reference regexes ignore footnote definitions.
- Acceptance: renderer tests (reference, definition, back-link); PDF export includes the footnote list.

**F5. Numbered captions for figures and tables in notes**
- Labels: `enhancement`, `area: notes`, `effort: m`, `priority: medium`
- Problem: figures and tables have no captions or numbers.
- Scope: an image title becomes "Figure N. Title", and a `Table: ...` paragraph above a table becomes "Table N. ...", numbered in document order by the Qt-free renderer; a Caption field in Insert Chart and Insert Image; the `=WxH` parsing accepts a title.
- Acceptance: numbering follows document order and ignores code blocks and escaped images; existing notes without titles render unchanged; captions appear in the preview and the PDF.
- Depends on: nothing. Coordinate dialog changes with #739.

**F6. Show out-of-date chart snapshots and refresh them all**
- Labels: `enhancement`, `area: notes`, `effort: m`, `priority: medium`
- Problem: a snapshot silently diverges from its chart, and refresh is one snapshot at a time.
- Scope: store a render-input hash on the snapshot `Image` (round-trips through `to_dict`, `from_dict` and `ImageDataManager`); an "out of date" status and badge in the Artefacts dialog; **Refresh all**, rendering one at a time; a warning before export about out-of-date snapshots and missing or external images.
- Acceptance: editing the chart or a dataset cell it plots marks the snapshot out of date, and undo clears it; refresh all is undoable as one step; round-trip test through the real storage path.
- Depends on: serialised renders (#523), or a queue in this issue.

**F7. PDF export options for notes: title block, page size and print preview**
- Labels: `enhancement`, `area: notes`, `effort: m`, `priority: low`
- Scope: an export dialog with title (the note name by default), author and date, A4 or Letter, and margins, remembered in `ApplicationConfig` (with `reset_defaults()`, `validate()` and `update_from_mapping()`); **Print preview** with `QPrintPreviewDialog`.
- Acceptance: the settings persist and reset; the preview and the PDF have the same page count.

**F8. Cross-references to figures, tables and sections in notes**
- Labels: `enhancement`, `area: notes`, `effort: m`, `priority: low`
- Scope: labels on captions and headings; references as #615 links (`pandaplot://item/<note_id>#<label>`) rendered as "Figure N", "Table N" or the heading text; an "Insert reference" picker; broken references styled like #615 broken links; plain text in exports.
- Acceptance: numbers update when a figure is inserted above; a deleted target shows as broken, and undo restores it; references work across notes in a folder export (F10).
- Depends on: #615, F5.

**F9. Reorder items within a folder in the project tree**
- Labels: `enhancement`, `area: app-shell`, `effort: m`, `priority: medium`
- Problem: the order of the items in a folder is fixed at creation, so section notes cannot be put in reading order.
- Scope: a drop between siblings reorders them (`MoveItemCommand` with a target index, or a new `ReorderItemCommand`), plus keyboard Move Up and Move Down; the order is already persisted, so no migration.
- Acceptance: undo and redo restore the exact index; the order survives save and load; accessible keyboard path.

**F10. Export a folder of notes as one report**
- Labels: `enhancement`, `area: notes`, `effort: l`, `priority: low`
- Scope: concatenate the notes of a folder in tree order, with an optional title page (folder name, "About this project"), an optional page break between notes, one figure and table numbering across all notes, cross-references across notes, and an optional table of contents from headings (`toc`); export to PDF first.
- Acceptance: numbering and references are continuous across notes; nested folders follow a documented rule; the output equals the per-note export when the folder holds one note.
- Depends on: F1, F5, F9; F7 and F8 optional. Relates to #269 (whole-project readable export).

**F11. Export notes to ODT, HTML and a Markdown bundle**
- Labels: `enhancement`, `area: notes`, `effort: m`, `priority: low`
- Scope: ODT from the same `QTextDocument` as the PDF; self-contained HTML with gallery images inlined; Markdown with an `assets/` folder, relative image paths, #615 links as plain text and LaTeX kept. Exporters are services that #269 can register.
- Acceptance: equations and images survive each format (tests open the ODT ZIP and parse the HTML); no new dependency.
- Relates to: #269, #106.

Existing issues that already cover parts of this: #615 (links, the base for F8), #269 (export registry and whole-project export, related to F10 and F11), #527 and #523 (live embeds; #523 also affects F6), #850 and #852 (saving reliability), #739, #740 and #750 (note dialogs and toolbar on the design system), #565 (end-to-end tests for notes), #213 (duplicating a note, an alternative to user templates), #265 (tags; `Note.tags` has no UI), #13 (translating templates), #264 and #521 (lab notebook and media as data, deferred).

---

## 7. Open questions

1. **Folder or report item.** Does anyone need the same note in two reports? If not, folder export (F10) is enough.
2. **Caption syntax.** Image title (recommended) or implicit figures? Does a `Table:` line read naturally to students, or should Insert Table write it for them?
3. **Numbering scope and wording.** Per note or per exported folder (both, depending on the export)? "Figure" or "Fig."? This becomes a translation question with #13.
4. **Cross-reference syntax.** Settle the label and link form once #615 merges: the fragment on the note link, and the label format.
5. **Live or frozen figures.** Do teachers want reports that update, or the figure the student saw? This plan assumes frozen figures with staleness warnings.
6. **Editable format.** Is ODT acceptable to schools, or is DOCX a must? Worth asking users before ruling out DOCX.
7. **Snapshot hash and schema.** An older build would drop the render hash on save, which loses only the staleness information. Is that acceptable without bumping `CURRENT_SCHEMA_VERSION`?
8. **Templates.** Which subjects (physics lab, biology, statistics project), who writes them, and should users be able to save their own?
9. **"About this project".** Should it render gallery images, and should it be the title page of an exported report?
