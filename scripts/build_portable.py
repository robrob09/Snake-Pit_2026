import os
import subprocess
import sys
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[1]
SOURCE_DIR = ROOT_DIR / "source"
RESOURCES_DIR = SOURCE_DIR / "resources"
APP_ICON = RESOURCES_DIR / "icons" / "icon.ico"
DIST_DIR = ROOT_DIR / "dist" / "SnakePit"
APP_DATA_DIR = DIST_DIR / "AppData"


def main():
    if not RESOURCES_DIR.is_dir():
        raise FileNotFoundError(f"Resources directory not found: {RESOURCES_DIR}")
    if not APP_ICON.is_file():
        raise FileNotFoundError(f"Application icon not found: {APP_ICON}")

    add_data_separator = ";" if os.name == "nt" else ":"

    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        "--icon",
        str(APP_ICON),
        "--name",
        "SnakePit",
        "--paths",
        str(SOURCE_DIR),
        "--add-data",
        f"{RESOURCES_DIR}{add_data_separator}resources",
        "--hidden-import",
        "PyQt5.QtSvg",
        "--workpath",
        str(ROOT_DIR / "build" / "pyinstaller-work"),
        "--specpath",
        str(ROOT_DIR / "build"),
        "--distpath",
        str(DIST_DIR),
        str(ROOT_DIR / "main.py"),
    ]
    subprocess.run(command, cwd=ROOT_DIR, check=True)
    APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
    print(f"Portable build created: {DIST_DIR}")
    print(f"Executable: {DIST_DIR / 'SnakePit.exe'}")
    print(f"AppData: {APP_DATA_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
