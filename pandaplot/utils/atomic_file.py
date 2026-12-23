"""Write a file so that a failure part-way leaves the previous file untouched."""
import contextlib
import os
import secrets
import shutil
from collections.abc import Generator


def create_sibling_temp_file(target: str, *, suffix: str = "") -> tuple[str, int]:
    """Create an empty, uniquely named temporary file in the directory of ``target``.

    The file sits in the same directory so ``os.replace`` onto ``target`` is a same-filesystem rename. It is created
    with ``os.open(..., 0o666)`` rather than ``tempfile.mkstemp`` so that, like a file opened normally, a newly written
    file gets the permissions the user's umask allows instead of owner-only ``0o600``.

    Args:
        target: The resolved path of the file that will be replaced.
        suffix: Appended to the temporary name, for writers that look at the extension.

    Returns:
        The temporary file's path and an open, writable file descriptor for it.
    """
    directory, name = os.path.split(target)
    flags = os.O_RDWR | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    while True:
        temp_path = os.path.join(directory, f".{name}.{secrets.token_hex(4)}.tmp{suffix}")
        try:
            mode = 0o600 if os.path.exists(target) else 0o666
            return temp_path, os.open(temp_path, flags, mode)
        except FileExistsError:
            continue


@contextlib.contextmanager
def replace_on_success(filepath: str | os.PathLike[str]) -> Generator[str]:
    """Yield a temporary path to write to; it replaces ``filepath`` when the block succeeds.

    The temporary file has the same extension. A symlinked target is followed, and an existing file keeps its
    permissions. If the block raises, the temporary file is removed and the target is left as it was.
    """
    target = os.path.realpath(filepath)
    temp_path, fd = create_sibling_temp_file(target, suffix=os.path.splitext(target)[1])
    os.close(fd)
    try:
        yield temp_path
        if os.path.exists(target):
            shutil.copymode(target, temp_path)
        os.replace(temp_path, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temp_path)
        raise
