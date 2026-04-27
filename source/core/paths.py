import json
from pathlib import Path
import sys


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def get_portable_root() -> Path:
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def get_app_data_dir() -> Path:
    path = get_portable_root() / "AppData"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_user_data_path(filename: str) -> Path:
    path = Path(filename)
    if path.name != filename:
        raise ValueError("filename must not contain path separators")
    return get_app_data_dir() / filename


def get_resource_path(relative_path: str) -> Path:
    if is_frozen():
        base = Path(getattr(sys, "_MEIPASS"))
    else:
        base = Path(__file__).resolve().parents[1]
    return base / relative_path


def ensure_json_file(path: Path, default_data):
    path = Path(path)
    if path.exists():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as file:
        json.dump(default_data, file, ensure_ascii=False, indent=2)
    return path


def ensure_user_json_file(filename: str, default_data):
    return ensure_json_file(get_user_data_path(filename), default_data)
