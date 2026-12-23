"""Tests for setup_logging."""

import logging

import pytest

from pandaplot.utils.log import MAX_LOG_BYTES, setup_logging


class _TrackingHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.closed = False

    def emit(self, record: logging.LogRecord) -> None:
        pass

    def close(self) -> None:
        self.closed = True
        super().close()


@pytest.fixture
def clean_root_logger():
    root = logging.getLogger()
    original_handlers = root.handlers[:]
    original_level = root.level
    root.handlers = []
    try:
        yield root
    finally:
        for handler in root.handlers[:]:
            handler.close()
        root.handlers = original_handlers
        root.setLevel(original_level)


def _file_handlers(root: logging.Logger) -> list[logging.FileHandler]:
    return [h for h in root.handlers if isinstance(h, logging.FileHandler)]


def test_setup_logging_closes_handlers_from_previous_call(tmp_path, clean_root_logger):
    root = clean_root_logger
    setup_logging(tmp_path / "first.log", cli_level=None)
    (first_handler,) = _file_handlers(root)
    assert first_handler.stream is not None

    setup_logging(tmp_path / "second.log", cli_level=None)

    assert first_handler not in root.handlers
    assert first_handler.stream is None
    (second_handler,) = _file_handlers(root)
    assert second_handler is not first_handler


def test_setup_logging_leaves_foreign_handlers_untouched(tmp_path, clean_root_logger):
    root = clean_root_logger
    foreign = _TrackingHandler()
    root.addHandler(foreign)

    setup_logging(tmp_path / "app.log", cli_level=None)
    setup_logging(tmp_path / "app.log", cli_level=None)

    assert foreign in root.handlers
    assert not foreign.closed
    assert len(_file_handlers(root)) == 1


@pytest.mark.parametrize("blocked", ["file", "folder"])
def test_a_log_file_that_cannot_be_opened_does_not_stop_startup(tmp_path, clean_root_logger, capsys, blocked):
    if blocked == "file":
        log_file = tmp_path / "app.log"
        log_file.mkdir()  # A folder where the log file should be.
    else:
        (tmp_path / "logs").write_text("a file where the log folder should be")
        log_file = tmp_path / "logs" / "app.log"

    logger = setup_logging(log_file)
    logger.info("still running")

    assert _file_handlers(clean_root_logger) == []
    output = capsys.readouterr().err
    assert f"Could not open the log file {log_file}" in output
    assert "still running" in output


def test_a_large_log_is_rolled_over_at_startup(tmp_path, clean_root_logger):
    log_file = tmp_path / "app.log"
    rolled = tmp_path / "app.log.1"
    rolled.write_text("oldest")
    log_file.write_bytes(b"x" * (MAX_LOG_BYTES + 1))

    setup_logging(log_file, cli_level=None).info("new session")

    assert rolled.stat().st_size == MAX_LOG_BYTES + 1
    assert "new session" in log_file.read_text(encoding="utf-8")
    assert log_file.stat().st_size < 1000


def test_a_small_log_is_appended_to(tmp_path, clean_root_logger):
    log_file = tmp_path / "app.log"
    log_file.write_text("previous session\n", encoding="utf-8")

    setup_logging(log_file, cli_level=None).info("new session")

    text = log_file.read_text(encoding="utf-8")
    assert text.startswith("previous session\n")
    assert "new session" in text
    assert not (tmp_path / "app.log.1").exists()


def test_a_large_log_that_cannot_be_renamed_is_still_used(tmp_path, clean_root_logger):
    log_file = tmp_path / "app.log"
    log_file.write_bytes(b"x" * (MAX_LOG_BYTES + 1))
    (tmp_path / "app.log.1").mkdir()  # A file cannot replace a folder.

    setup_logging(log_file, cli_level=None).info("new session")

    assert log_file.read_bytes().rstrip().endswith(b"new session")
