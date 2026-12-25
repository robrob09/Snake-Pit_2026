from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import NamedTemporaryFile
import time

from PyQt5.QtCore import QLockFile, QStandardPaths


APP_NAME = "SnakePit"
TIMEOUT_CSV = "turn_timeouts_live.csv"
_LEGACY_FILES = ("settings.json", "anti_afk_messages.json", "party-start.mp3", TIMEOUT_CSV, "auth.json")


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def _legacy_dir() -> Path:
    if is_frozen():
        executable = Path(sys.executable).resolve()
        if sys.platform == "linux" and os.environ.get("APPDIR") and os.environ.get("APPIMAGE"):
            if executable.is_relative_to(Path(os.environ["APPDIR"]).resolve()):
                executable = Path(os.environ["APPIMAGE"]).resolve()
        return executable.parent / "AppData"
    return Path(__file__).resolve().parents[2] / "AppData"


def get_app_data_dir() -> Path:
    # Keep the same identity for python, console entry points and frozen binaries.
    base = QStandardPaths.writableLocation(QStandardPaths.GenericDataLocation)
    if not base or not Path(base).is_absolute():
        raise OSError("No user data directory available")
    path = Path(base) / APP_NAME
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def get_user_data_path(filename: str) -> Path:
    path = Path(filename)
    if not filename or filename == ".." or path.name != filename:
        raise ValueError("filename must not contain path separators")
    return get_app_data_dir() / filename


def default_export_path() -> Path:
    directory = Path(QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation))
    return (directory if directory.is_absolute() and directory.is_dir() else Path.home()) / TIMEOUT_CSV


def get_resource_path(relative_path: str) -> Path:
    if is_frozen():
        base = Path(getattr(sys, "_MEIPASS"))
    else:
        base = Path(__file__).resolve().parents[1]
    return base / relative_path


@contextmanager
def file_lock(path, timeout_ms=5000):
    """Lock a stable sidecar, since replacing a file changes its inode."""
    Path(path).parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = QLockFile(str(path) + ".lock")
    lock.setStaleLockTime(0)  # A live process may be copying a large log.
    # Qt's exponential backoff can starve short journal writes under contention.
    # Sleep outside Qt so another Python thread can finish and release the lock.
    deadline = time.monotonic() + timeout_ms / 1000
    retryable = {QLockFile.LockFailedError}
    if os.name == "nt":
        # Windows can deny access while another process is deleting the lock file.
        retryable.add(QLockFile.PermissionError)
    while not lock.tryLock(0):
        if lock.error() not in retryable or time.monotonic() >= deadline:
            raise OSError("Could not lock user data")
        time.sleep(0.01)
    try:
        yield
    finally:
        lock.unlock()


@contextmanager
def atomic_output(path, *, overwrite=True, **options):
    """Publish a complete file, with private permissions, on the same filesystem."""
    path = Path(path)
    temp = NamedTemporaryFile(dir=path.parent, delete=False, **options)
    name = Path(temp.name)
    try:
        with temp:
            yield temp
        if overwrite:
            name.replace(path)
        else:
            # Also respect a file created by an external editor during migration.
            try:
                if os.name == "nt":
                    name.rename(path)  # On Windows rename fails if the destination exists.
                else:
                    os.link(name, path)
            except FileExistsError:
                pass
    finally:
        name.unlink(missing_ok=True)


def migrate_legacy_data():
    """Import only known files, before creating defaults. Never restore cleared credentials."""
    source = _legacy_dir()
    if source.is_symlink() or not source.is_dir():
        return
    target = get_app_data_dir()
    marker = target / ".migrated-v1"
    if marker.exists():
        return
    with file_lock(marker):
        if marker.exists():
            return
        found = False
        for name in _LEGACY_FILES:
            old, new = source / name, target / name
            if old.is_symlink() or not old.is_file():
                continue
            found = True
            with file_lock(new):
                if os.path.lexists(new):
                    continue
                with old.open("rb") as src, atomic_output(new, overwrite=False) as dest:
                    shutil.copyfileobj(src, dest)
        if found:
            marker.touch(mode=0o600)


def write_json(path, data, *, overwrite=True):
    with atomic_output(path, mode="w", encoding="utf-8", overwrite=overwrite) as file:
        json.dump(data, file, ensure_ascii=False, indent=2)


def ensure_user_json_file(filename: str, default_data):
    path = get_user_data_path(filename)
    with file_lock(path):
        if not path.exists():
            write_json(path, default_data, overwrite=False)
    return path
