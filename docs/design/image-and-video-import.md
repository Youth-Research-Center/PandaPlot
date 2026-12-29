# Importing Images and Video as Experiment Data

Investigation for [#521]. User feedback asked whether images or video can be imported, for example as the record of an
experimental method, or as a picture of a graph or table someone has already made. This document maps what PandaPlot
does today and what each workflow would take, and proposes follow-up issues. Nothing here is built yet. File references
are to `main` at `fdd95e52`. Statements marked *(not verified)* were not checked for this document.

---

## Summary and recommendation

The feedback covers four workflows:

1. **Reference media** (a photo of the set-up, a screenshot of a result) is already supported: image galleries, albums,
   crop/rotate/resize and embedding in notes. The gaps are small, but one is a real bug: **portrait phone photos show
   sideways**, because EXIF orientation is ignored everywhere except the project cover image.
2. **Digitizing a picture of a plot** gives the best value for its cost. A manual digitizer (calibrate the axes, click
   the points) needs no new dependency, can reuse the image canvas that the measurement tools of [#354] need anyway, and
   produces an ordinary dataset that charts and fits already handle.
3. **Extracting a table from a picture (OCR)** is not worth bundling. OCR engines add 30 to 600 MB of wheels per
   platform, and tables in class are short. Importing text from the clipboard gets most of the benefit, because
   operating systems and phones can already copy text out of a picture.
4. **Video for frame-based measurement** has the most value for physics teaching (the [Tracker] workflow) and is the
   largest piece of work. Build it in steps: an ordered frame series in a gallery (no new dependency), then point
   tracking (already the last sub-issue of [#354]), then extracting frames from a video file with Qt Multimedia, which
   already ships in the PySide6 wheels PandaPlot depends on, after a spike. Do not store video files inside projects.

Recommended order: a Help topic and the EXIF fix; then single-image measurement ([#354]) built as a shared canvas and
coordinate system; then plot digitizing; then frame series, tracking and video frame extraction. Clipboard import of
tables and images can happen at any time. Bundled OCR, video stored in projects and automatic curve extraction are not
recommended now.

## The workflows

| Workflow | Classroom example | Value | Today | Recommendation |
| --- | --- | --- | --- | --- |
| Reference media | Photo of the apparatus, screenshot of a result | Medium | Galleries, albums, editing, notes | Polish: EXIF bug, clipboard paste, HEIC/TIFF. Report assembly is [#522] |
| Digitize a plot | Textbook figure, published data to compare with, photo of a hand-drawn graph | Medium to high | Nothing | Manual digitizer on the shared canvas |
| Extract a table | Photo of a printed or handwritten table | Low to medium | Pasting tab-separated text into a dataset | Clipboard import; no bundled OCR |
| Measure on video | Falling ball, projectile, pendulum, cart on a ramp, filmed with a phone | High for physics | Nothing ([#354] lists frame series as "later") | Frame series, tracking, then video frame extraction |

## What exists today

**Image items and storage.**

- `Image` and `ImageGallery` (`pandaplot/models/project/items/image.py`). A gallery is an `ItemCollection` whose
  `accepts_item()` takes only images and galleries; an album is a gallery inside a gallery. An image stores
  `source_file`, `storage_mode` (`"copied"` or `"external"`), `image_ext`, `width`, `height`, `size_bytes` and three
  chart-snapshot fields. Its bytes are kept in memory (`set_bytes()`/`get_bytes()`), outside `to_dict()`.
- `ImageDataManager` (`pandaplot/storage/image_data_manager.py`) writes the bytes to `items/<id>.<ext>` and builds the
  metadata JSON **field by field**, not from `to_dict()`, so a new `Image` field must be added in both places.
- `ProjectDataManager.save()` rewrites the whole ZIP on every save, with `ZIP_DEFLATED` for every entry except the cover
  image, which is `ZIP_STORED` because deflating PNG again "only costs time". `load()` reads every entry into memory.
  Auto-save is on by default every 120 s (`AutoSaveConfig`) and saves the whole project (`AutoSaveManager._on_timer`).
- The order of a gallery's children is kept in `project.json`, but nothing treats it as meaningful.

**Import.** `ImageImportDialog` takes local files or one URL, copied into the project or linked. Its filter
(`IMAGE_FILE_FILTER` in `pandaplot/utils/file_filters.py`) offers png, jpg, jpeg, gif, bmp and webp.
`ImportImagesCommand` reads and downloads inside `execute()`, and its `redo()` runs `execute()` again with new ids
([#729]). The planned 1e dialog ([#732]), queue service ([#730]) and background downloads ([#731]) are specified in
`docs/design/handoff/07_image_import/`; its 1d gallery mock-up also has an "Insert into chart" entry that nothing
implements or tracks. `CreateImageFromBytesCommand` adds an image from PNG bytes in memory (used for chart snapshots)
and is the natural entry point for pasted images and extracted video frames.

**Viewing and editing.**

- `ImageGalleryTab`: grid and list views, albums, drag-and-drop, copy and move between galleries, and a lightbox with
  previous/next. `_sorted_children` sorts by name, type, dimensions, size or date; the name sort is plain lower-case, so
  `frame10` comes before `frame2`.
- `ImageEditorDialog` with `CropCanvas` (`pandaplot/gui/dialogs/image/`): crop, rotate and resize with a dialog-local
  undo stack, committed as one `EditImageCommand`. `CropCanvas` maps widget and image coordinates, but only fits the
  image to the widget (no zoom) and uses integer `QRect` coordinates.
- `SketchCanvas` (`pandaplot/gui/components/tabs/sketch/sketch_canvas.py`) is a `PGraphicsView` with Ctrl+wheel zoom,
  panning, a zoom-scaled hit tolerance and a tool manager: the closest existing base for placing points on an image.

**Images in notes.** Notes refer to gallery images by id (`![alt](<image id>)`, inserted by
`NoteEditorWidget.insert_image_from_picker`) and resolve them at render time. For data import, what matters is only that
a picture in a gallery can be shown in a note without a copy. Notes as a methods-and-results report are [#522], links
from notes to items (`[Name](pandaplot://item/<item_id>)`) are [#615], and an experiment log is [#264]. The note preview
opens external links (`setOpenExternalLinks(True)` in `NotePreviewBrowser`), so a link to an online video already works;
links to local video files were not tried *(not verified)*.

**Measurement.** Nothing is merged. [#354] (open, `effort: l`) proposes a measurement canvas modelled on `CropCanvas`,
calibration fields on `Image` and export to a dataset, and its triage comment splits it into four sub-issues, the last
being tracking across a frame series. "Analyze Measurements" (`MeasurementAnalysisWizard`,
`pandaplot/services/measurement_analysis/`) already means repeated-measurement statistics, so image tools need another
name, for example "Measure on image".

**Where the data goes.** `ImportDataCommand` reads in the background through `TaskScheduler` without an undo slot, and
`AddImportedDatasetsCommand` adds the result as one undo step. `AnalyzeMeasurementsCommand` puts its result dataset in
the source's parent. Once data is a `Dataset`, charts, derivatives and smoothing (`pandaplot/analysis/`) and polynomial,
sine and damped-sine fits (`pandaplot/services/fit/fit_service.py`) all apply. `pandaplot/examples/damped_pendulum/` is
the analysis half of a pendulum-video exercise.

**Packaging.**

- Installers are built with pyside6-deploy and Nuitka 4.0 from `pysidedeploy.spec`: `modules = Core,Gui,Widgets,Svg`
  and a plugin list with `imageformats` but not `multimedia`.
- The `pyside6` dependency installs `pyside6-addons`, which contains QtMultimedia with an FFmpeg backend. Checked on
  macOS (PySide6 6.11.2): the FFmpeg libraries take about 37 MB (libavcodec alone 28.3 MB); Qt logs "FFmpeg version
  7.1.5 LGPL version 2.1 or later" and decodes H.264, H.265, MPEG-4 and Motion JPEG in MP4, QuickTime, AVI and
  Matroska. On macOS Qt also reads `heic`/`heif` (macOS-only `libqmacheif` plugin) and `tif`/`tiff`. Windows and Linux
  were not checked.

## Gaps

1. **EXIF orientation is ignored.** `QImage.loadFromData()`, `QPixmap.loadFromData()` and `QImageReader.size()` return
   the stored pixel orientation unless `setAutoTransform(True)` is set. Checked with a 400×100 JPEG with orientation 6:
   it loads as 400×100, and as 100×400 with auto-transform. The import's size probe, thumbnails, lightbox, editor, note
   preview and note image picker all use the plain calls; only `pandaplot/services/project/cover_image.py` sets
   auto-transform. Portrait phone photos show sideways, and measurements on them would use the wrong frame.
2. **The file filter hides formats Qt can read**, such as HEIC from iPhones and TIFF from scanners and microscopes.
3. **Images cannot be pasted.** Nothing handles image data on the clipboard, so a screenshot must be saved first.
4. **No zoomable canvas for placing points**, and **no calibration or coordinate system** on images.
5. **Results cannot sit next to the image.** A gallery refuses datasets, so [#354]'s plan to create the dataset "in the
   same folder as the source Image" fails for gallery images. Use the nearest ancestor that accepts datasets.
6. **No frame series**: no frame index or time step, no natural sort, no "stored order" sort.
7. **No video decoding** in the app or the installer.
8. **Pasting text is fragile.** `DatasetTableView.pasteSelection()` splits on tabs only, and a paste that grows the
   dataset by more than one row or past the last column fails ([#771], [#789]). The import wizard detects delimiters,
   including whitespace, but only reads files.
9. **Media-heavy projects save slowly.** Every save, including auto-save, rewrites the archive and deflates JPEG and PNG
   data again for no gain; opening loads every entry into memory.

## Options per workflow

### Reference media

The model is fine; polish it. Decode through one helper that applies EXIF orientation (gap 1). Offer every format
`QImageReader.supportedImageFormats()` reports, in the queue service's format check ([#730]). Paste images from the
clipboard into a gallery (gap 3); pasting into a note would store the image in a gallery next to the note, as chart
snapshots do, and should be agreed with [#522]. For video as a record of the method, a link in a note works today for
online video. A "linked file" item that opens a local video in the system player is a new item type (tree, icons, tabs,
persistence, schema) and should wait until someone asks (open question 4).

### Digitizing a picture of a plot

| Option | How it works | Dependencies | Effort | Notes |
| --- | --- | --- | --- | --- |
| A. Manual, with axis calibration | Click reference points on the axes and type their values, choose linear or log per axis, click the data points, export | None | `m` on the shared canvas, `l` without | Works on photos and screenshots; the manual mode of [WebPlotDigitizer] |
| B. Semi-automatic, by colour | Pick the curve colour, sample it column by column in a region | NumPy | `m` to `l` | Good on clean screenshots, poor on photos (lighting, grid lines, JPEG artefacts); an add-on to A |
| C. Automatic chart parsing | Machine-learning models | Large | `xl` | Out of scope |

For option A:

- **Calibration.** Two points per axis give a scale and offset per axis but assume the axes are aligned with the image,
  and a photo of a page is usually slightly rotated. Fit an affine transform instead (exact from three non-collinear
  points, least squares from more), which handles rotation and skew. Perspective correction from the plot's four corners
  (a homography, NumPy only) can come later. Log axes are calibrated in log10 space.
- **Output.** One dataset per series, with X and Y columns named after the axis labels the user enters, because series
  have different X values and charts take series from datasets.
- **Persistence.** Store the calibration and points with the image, so the user can reopen, add a point, fix a wrong
  click and update the dataset. The first export creates the dataset; later updates replace its data in place (same id,
  same column ids), so charts built on it keep working.
- **Licence.** WebPlotDigitizer is AGPL-3.0 and Tracker GPL-3.0, so their code cannot be copied into PandaPlot (MIT).
  The techniques (affine calibration, colour averaging) are well known and can be reimplemented.

### Extracting a table from a picture

Wheel sizes are from PyPI on 2026-12-28 (compressed).

| Option | Dependencies | Notes |
| --- | --- | --- |
| Text recognition outside PandaPlot, then paste | None | macOS Live Text, Windows Snipping Tool text actions and phone apps can copy text from a picture *(not verified per OS version)* |
| Tesseract via pytesseract | pytesseract is only a wrapper; the Tesseract executable and language data must be shipped per platform | Apache-2.0; three native builds to package |
| RapidOCR | rapidocr 27.3 MB, onnxruntime 17 to 28 MB, opencv-python-headless 26 to 64 MB, plus Pillow, Shapely and others | Apache-2.0 and MIT; 70 to 120 MB per platform |
| EasyOCR | Requires torch: 125 MB (macOS arm64), 132 MB (Windows), 547 MB (Linux x86_64) | Too large |
| Table structure (img2table) | MIT; requires opencv-contrib-python and an OCR engine | Text recognition alone gives no rows and columns |
| OS APIs (macOS Vision, Windows.Media.Ocr) | pyobjc or WinRT bindings | No Linux; Nuitka support not checked |
| Cloud OCR | None | Student data leaves the machine; API keys; not suitable for schools |

Handwriting is a known weakness of the open-source engines *(not verified)*. Recommendation: no bundled OCR. Add a
clipboard source to the import wizard (`ImportWizardDialog` with `pandaplot.services.data_import`, which already detect
the delimiter and header), and fix [#771] and [#789] so pasting into an existing table works. Revisit OCR as an optional
extra only if users still ask.

### Video for frame-based measurement

Video analysis of motion is a standard school physics activity, and PandaPlot's advantage over [Tracker] (GPL-3.0) is
that tracked data lands directly in its derivatives and fits. The chain is: video, frames with timestamps, calibration
(scale from a ruler in the plane of motion, origin, axis directions), points per frame per object, a dataset (t, x, y),
velocity and acceleration, and a fit (a parabola gives g for a projectile; a damped sine fits a pendulum).

**Where the video lives.**

| Option | For | Against |
| --- | --- | --- |
| Copy the video into the project | Self-contained | Phone video is roughly 100 MB or more per minute at 1080p *(estimate)*; it is rewritten and deflated on every save and auto-save and loaded into memory on open |
| Link the video file | Small project | Breaks when the file moves or the project is shared, like external images |
| Extract frames into a frame series | The project holds only what is measured, as ordinary images that galleries, notes and the canvas handle; range, step, crop and downscaling bound the size (10 s at 30 fps is 300 frames of a few hundred KB each at full HD, rough estimate) | Needs an extraction step and a decoder |

Recommendation: extract frames into a frame series and keep the source path only as a reference.

**Decoder.**

| Option | Licence | Size | Frame accuracy | Packaging |
| --- | --- | --- | --- | --- |
| Qt Multimedia (`QMediaPlayer` and `QVideoSink`, `QVideoFrame.toImage()`) | LGPL (Qt, FFmpeg 7.1.5 LGPL build) | Already installed; installer grows by about 40 MB on macOS (FFmpeg, plugins, QtMultimedia) | Playback API: millisecond `setPosition()`, frames with `startTime()`, no documented frame step or exact seek. Must be checked | Add `Multimedia` to `modules` and `multimedia` to `plugins` in `pysidedeploy.spec`; Nuitka handling of FFmpeg not checked |
| [PyAV] | BSD-3-Clause; wheels bundle FFmpeg (that build's licence not checked) | 20 to 30 MB wheel | Decodes every frame with its timestamp | Binary extension; Nuitka not checked |
| OpenCV (headless) | Apache-2.0 | 26 to 64 MB wheel | Backend-dependent *(not verified)* | Large; mainly useful later for automatic tracking |
| imageio-ffmpeg | BSD-2-Clause wrapper around a bundled `ffmpeg` executable (its licence not checked) | 23 to 68 MB wheel | Through the ffmpeg command line | Subprocess; its README recommends PyAV |

Recommendation: spike Qt Multimedia first (no new Python dependency, already installed); fall back to PyAV if it cannot
deliver every frame with a reliable timestamp.

**Frame series.** Ordered frames with a frame interval (or fps) and a start time. The interval must be editable, because
slow-motion phone videos often store a playback rate that differs from the capture rate *(not verified per device)*.
Image sequences import in natural order (`frame2` before `frame10`). Calibration belongs to the series (one camera
set-up), which answers [#354]'s second open question for series: per image for single images, per series for frames.
Optional fields on `ImageGallery` are cheaper than a new item type, which would touch the tree, icons, visitors and tabs
(open question 2). Either way, bump `CURRENT_SCHEMA_VERSION`, since an older build would drop the data.

**Tracking.** Manual first: click the object in each frame, with automatic advance and frame skipping. Automatic
tracking by template matching near the last point could follow (NumPy/SciPy cross-correlation, performance not checked,
or OpenCV). The output has frame, t, x and y for each track. Perspective, lens distortion and motion out of the
calibrated plane are not corrected; Help should say so.

**Undo.** Decode on a worker thread with progress and cancel, then add the prepared frames in one undoable command whose
`redo()` replays the same items without decoding (the pattern of `ImportDataCommand` and of [#729]); `cleanup()` drops
the bytes.

## A shared foundation for measurement, digitizing and tracking

If [#354]'s first two sub-issues build these pieces in a general form, digitizing becomes "an axis calibration mode plus
export" instead of a second canvas, and tracking reuses both.

1. **Image annotation canvas** on `PGraphicsView`, like `SketchCanvas`, not an extension of `CropCanvas`: zoom, pan,
   float image coordinates, point, line and polygon overlays, and arrow-key nudging for keyboard use.
2. **Image coordinate system**: a frozen dataclass mapping pixels to world coordinates through an affine transform
   (origin, axis directions, scale per axis) with optional log10 per axis. Measurement uses the simple case (a scale from
   a reference line, optionally an origin and angle); digitizing fits the full transform from axis points; tracking uses
   the measurement case for a whole series.
3. **Annotation storage** with the image (or series), round-tripping through both `Image.to_dict()`/`from_dict()` and
   `ImageDataManager`, with a schema bump. The image keeps the id of the dataset it last exported to, so `Dataset` needs
   no new field. `DeleteItemCommand`'s `deepcopy` snapshot covers plain fields, and `deepcopy` shares `bytes` objects
   (checked), so snapshots do not double image memory.
4. **Export**: one command that creates the dataset at the nearest ancestor accepting datasets, or replaces the data of
   the dataset exported before.
5. **Commit model**: a local undo stack inside the tool, like `ImageEditorDialog`, committed as one `CompositeCommand`
   (annotations plus dataset); `undo()`/`redo()` look the image and dataset up by id.

## Dependencies and packaging

Everything except video decoding and OCR needs no new dependency (NumPy is already one). Video frame extraction with
Qt Multimedia adds no Python dependency, but adds about 40 MB to the macOS installer and ships FFmpeg (LGPL) next to Qt
(LGPL); `THIRD_PARTY_NOTICES.md` covers only the icons today, so the release notices need a review. Release builds
compile with Nuitka, so new packages need explicit imports (AGENTS.md), and native libraries and Qt plugins must be
listed in `pysidedeploy.spec`.

## Recommended plan and ordering

| Phase | Work | Why |
| --- | --- | --- |
| 0 | Help topic (A), EXIF fix (B) | Answers the feedback now; B is a bug and a prerequisite for measuring photos |
| 1 | [#354] single-image measurement, split as in its triage comment, built as the shared foundation | Everything else reuses the canvas and coordinate system |
| 2 | Plot digitizing (D) | Best value for cost once phase 1 exists |
| Any time | Clipboard table import (C), clipboard image paste (H), uncompressed image data (I) | Independent and small |
| 3 | Frame series (E), then the tracking sub-issue of [#354] | Works on image sequences (burst photos, frames exported with ffmpeg) before PandaPlot decodes video |
| 4 | Video spike (F), then video frame extraction (G) | Adds a decoder only once the measurement workflow has proven itself |

Not planned: bundled OCR, video stored in projects, automatic curve extraction. Reconsider each if users ask.

## Proposed follow-up issues

None of these is filed; they will be filed once maintainers agree on the plan.

**A. Explain in Help how to get data from images and video today.** Users ask, and today's answer (store pictures in a
gallery; use an external digitizer or Tracker and import its CSV; paste tab-separated text) is not written down.
Scope: a topic in `pandaplot/services/help/content/` and a section in `docs/USER_GUIDE.md`, updated as later issues
land. Acceptance: found by searching "photo", "video", "digitize", "OCR"; links work. Labels: `documentation`,
`area: notes`, `effort: xs`, `priority: medium`. Depends on: nothing (see open question 1).

**B. Show phone photos the right way up: apply EXIF orientation to gallery images.** Gap 1. Scope: one decoding helper
with `setAutoTransform(True)`, as in `cover_image.py`, used by every decode path and the import's size probe; the editor
saves upright pixels; stored width and height of images in existing projects are corrected. Acceptance: a regression
test with an orientation-6 JPEG shows upright dimensions in every path and in `width`/`height`; an older project opens
with upright images. Labels: `bug`, `area: notes`, `effort: s`, `priority: medium`. Depends on: nothing.

**C. Import a table from the clipboard.** Gap 8. Scope: a "From clipboard" source in `ImportWizardDialog`, reusing the
delimiter, header and preview handling of `pandaplot.services.data_import`, creating a new dataset. The import service
has no decimal-comma option today; adding one is optional. Acceptance: tests for comma, semicolon, tab and whitespace
text and ragged rows; undo and redo. Labels: `enhancement`, `area: data-editing`, `effort: s`, `priority: low`.
Depends on: nothing; pasting into an existing table also needs [#771] and [#789].

**D. Digitize data points from a picture of a plot.** Scope: open from an image; calibrate axes with reference points
(linear or log, affine fit from three or more points); add, move and delete points with zoom and local undo; several
series; export each to a dataset; reopen and update. Acceptance: calibration tests (linear, log, rotated image within
tolerance); save and reload through `ImageDataManager`; undo and redo of export and update with stable dataset and
column ids; an end-to-end test digitizing an image of a known plot. Labels: `enhancement`, `area: notes`, `effort: m`,
`priority: medium`. Depends on: the canvas and calibration sub-issues of [#354], and B.

**E. Frame series: treat an album as an ordered sequence of frames with a time step.** Gap 6. Scope: mark an album as a
frame series; frame interval or fps and start time; a "Frame order" sort; natural sort when importing an image
sequence; a calibration slot per series; schema bump. Acceptance: round-trip through the real storage path; natural sort
test; times from the interval; undo and redo; an older build refuses the file. Labels: `enhancement`, `area: notes`,
`effort: m`, `priority: low`. Depends on: B ([#730]'s folder import helps but is not required).

**F. Spike: extract video frames with timestamps using Qt Multimedia on Windows, macOS and Linux.** Scope: a throw-away
prototype that opens phone MP4 and MOV files (H.264, HEVC), extracts every frame and every nth frame, and compares frame
counts and timestamps with a reference tool; an installer build with `Multimedia` added, measured on each platform; a
review of what FFmpeg's licence requires for the installers. If Qt fails, repeat with PyAV. Acceptance: a written result
in the issue choosing Qt Multimedia or PyAV. Labels: `area: notes`, `effort: s`, `priority: low`. Depends on: nothing,
but only worth doing once E is planned.

**G. Extract frames from a video file into a frame series.** Gap 7. Scope: choose a video, preview it, pick the time
range, step, crop region and maximum frame size, with an estimate of the added project size; decode on a worker with
progress and cancel; add the frames in one undoable command whose `redo()` does not decode again; keep the source path
as a reference; prefill the frame interval and let the user change it. Acceptance: tests with a small generated video;
cancel leaves the project unchanged; undo and redo keep ids and bytes; no decoding on the main thread; the installer
smoke test opens a video. Labels: `enhancement`, `area: notes`, `effort: m`, `priority: low`. Depends on: E and F.

**H. Paste an image from the clipboard into a gallery.** Gap 3. Scope: paste in the gallery tab (shortcut and context
menu) through `CreateImageFromBytesCommand`; copied image files import like a file import. Pasting into notes is agreed
with [#522]. Acceptance: a test that puts an image on `QClipboard` and pastes it; undo and redo keep id and bytes.
Labels: `enhancement`, `area: notes`, `effort: s`, `priority: low`. Depends on: nothing.

**I. Store image data uncompressed in the project file.** Gap 9. Scope: `ImageDataManager.save()` writes image data
with `compress_type=zipfile.ZIP_STORED`, as the cover image already is; JSON stays deflated; measure the save time of an
image-heavy project before and after. Acceptance: a test of the entry's compression type; older projects still load.
Labels: `enhancement`, `area: notes`, `effort: xs`, `priority: low`. Depends on: nothing.

### Existing issues this plan relies on or amends

- [#354] Measurement tools: split as its triage comment proposes, with four amendments: build the canvas on
  `PGraphicsView` with zoom; make calibration a general image coordinate system; put result datasets at the nearest
  ancestor that accepts them; avoid the "Analyze Measurements" name. Its tracking sub-issue depends on E and outputs
  frame, t, x and y using the series calibration.
- [#730] Image import queue service: offer every format `QImageReader.supportedImageFormats()` reports; folder expansion
  with natural sort also serves E.
- [#729] Prepared payloads and a replaying `redo()`: the pattern for G.
- [#771], [#789] Paste bugs: needed to paste tables into an existing dataset.
- [#743], [#752] Image editor and gallery restyles: add the new Measure and Digitize entry points after them, or
  coordinate.
- [#522], [#615], [#264]: coordination only. [#400] (animated plots) shares the word "frame" but not the work.

## Open questions

1. Should Help point to external tools ([Tracker], [WebPlotDigitizer]) until PandaPlot has its own?
2. Frame series: optional fields on `ImageGallery`, or a new item type?
3. Should measurement, digitizing and tracking be modal dialogs, like the image editor, or tabs? Tracking hundreds of
   frames suggests a tab.
4. Is a linked local video as reference media wanted, or is a link in a note enough?
5. The 1d gallery mock-up has "Insert into chart". Should an image be drawable behind a chart at its calibrated extent?
   It would be the natural way to check a digitization, and nothing tracks it.
6. For an image in a gallery at the project root, should digitized datasets go to the root or to a dedicated folder?
7. If Qt Multimedia is hard to package on Linux, is video frame extraction on Windows and macOS only acceptable at first?

[#264]: https://github.com/Youth-Research-Center/PandaPlot/issues/264
[#354]: https://github.com/Youth-Research-Center/PandaPlot/issues/354
[#400]: https://github.com/Youth-Research-Center/PandaPlot/issues/400
[#521]: https://github.com/Youth-Research-Center/PandaPlot/issues/521
[#522]: https://github.com/Youth-Research-Center/PandaPlot/issues/522
[#615]: https://github.com/Youth-Research-Center/PandaPlot/issues/615
[#729]: https://github.com/Youth-Research-Center/PandaPlot/issues/729
[#730]: https://github.com/Youth-Research-Center/PandaPlot/issues/730
[#731]: https://github.com/Youth-Research-Center/PandaPlot/issues/731
[#732]: https://github.com/Youth-Research-Center/PandaPlot/issues/732
[#743]: https://github.com/Youth-Research-Center/PandaPlot/issues/743
[#752]: https://github.com/Youth-Research-Center/PandaPlot/issues/752
[#771]: https://github.com/Youth-Research-Center/PandaPlot/issues/771
[#789]: https://github.com/Youth-Research-Center/PandaPlot/issues/789
[PyAV]: https://github.com/PyAV-Org/PyAV
[Tracker]: https://github.com/OpenSourcePhysics/tracker
[WebPlotDigitizer]: https://github.com/automeris-io/WebPlotDigitizer
