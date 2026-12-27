# GUI test isolation

Status: approved. Milestone: **12. Test Suite Health**. Covers #591, #578 and #603, and most of the cost described in #552.

## 1. Problem

xdist workers sometimes die with a segmentation fault (Linux) or access violation (Windows) inside
`QApplication.setStyleSheet`. #648 found the mechanism: Qt walks a snapshot of every live widget and runs Python
callbacks on the way. If Python's automatic garbage collector runs in one of those callbacks, it can free a widget that
is still in the snapshot.

#648 fixed the app and the e2e fixture. Two causes remain in the tests:

1. **Unprotected calls.** Several test files call `setStyleSheet`, `setPalette` or `setFont` on the application without
   `paused_garbage_collection()`. After the #648 fix, `main` crashed again in one of them
   (`test_combo_box_style.py`, run 44493852804), once in 44 CI runs.
2. **Leaked windows.** 109 test files leave windows alive, 11,415 in one full run. One worker reached 134,000 live
   widgets. Every later application-wide style call visits all of them, which is slow and widens the crash window.

## 2. Measurements (4 cores, Python 3.13)

| Cleanup | Result |
|---|---|
| None | 7508 passed, 4m13s |
| Per file: `gc.collect()`, then delete every new window | two workers crashed |
| Per file: `gc.collect()`, then delete only unowned windows | one worker crashed, inside `gc.collect()` |
| **Per test: delete unowned windows through Qt, no `gc.collect()`** | **5 of 5 runs passed, 62-70 s** |

Two rules follow. Never delete a window that has a parent: combo box popups and menus are top-level windows owned by
another widget. Let Qt delete the window before Python collects its wrappers; collecting first frees a widget tree in
arbitrary order.

## 3. Design

### Sweep after every test

An autouse, function-scoped fixture in `tests/conftest.py`, with its logic in a small helper module:

- Before the test, record the C++ addresses of the live top-level widgets. Autouse function fixtures start after
  module-scoped ones, so shared widgets are recorded and survive.
- After the test, call `deleteLater()` on each new, valid top-level widget without a parent, then run the pending
  `DeferredDelete` events. Do not call `gc.collect()`.
- Do nothing, and import nothing from PySide6, when `PySide6.QtWidgets` is not loaded or no `QApplication` exists.
- It must finish after `qtbot` and the e2e `app_window` fixture, whose own leak check stays as strict as it is.

The sweep cleans up; it does not fail the test. Failing on leaks needs 109 files fixed first and belongs to #652.

### Protected style calls

One shared context manager for tests, next to `tests/gui/theme_testing.py`, saves the application's stylesheet, palette
and font, and restores them on exit. Both applying and restoring happen under `paused_garbage_collection()`. Use it in
every test that changes them: `test_combo_box_style.py`, `test_p_button_rendering.py` (which never restores today),
`test_number_input.py`, `test_theme_manager.py`, `test_project_details_button.py`, `test_apply_stylesheet_gc_safety.py`
and the e2e fixture, where it fits without changing what the test checks.

A source-scanning test fails when a file under `tests/` calls one of the three on an application object outside the
helper, with an explicit list of exceptions and reasons.

### Hover state (#603)

No test relies on the process-wide hover state any more: the remaining `mouseMove` calls target the sketch canvas or
call event handlers directly, and `WA_UnderMouse` is set explicitly. No change needed.

### Already solved

- The hang after a worker crash (#591) is fixed by `tests/xdist_crash_safe.py`.
- The 15 s import timeout (#603) is removed by the test-tiers change (#551).
- The JUnit upload already runs unless the job is cancelled. A cancelled run writes no JUnit file, so there is nothing
  to upload.

## 4. Tests

- An unowned window left by a test is gone afterwards; a window with a parent is not deleted separately; a window from a
  module-scoped fixture survives; a widget already deleted in C++ is skipped.
- Without `QApplication`, the sweep does nothing.
- The style helper restores all three properties after success and after an exception, with the collector paused for
  every call.
- The scan finds an unprotected call in a sample.

## 5. Acceptance

- 10 consecutive full parallel runs on Linux without a worker crash. The #578 criterion (10 runs on Windows) cannot be
  met here and is stated as open.
- No existing assertion is weakened. A test that relied on a leaked window is fixed at its cause.
- The suite's duration before and after is reported.
