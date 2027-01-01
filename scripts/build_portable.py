import argparse
import os
import platform
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path
from tempfile import TemporaryDirectory


ROOT_DIR = Path(__file__).resolve().parents[1]
SOURCE_DIR = ROOT_DIR / "source"
RESOURCES_DIR = SOURCE_DIR / "resources"
APP_ICON = RESOURCES_DIR / "icons" / "icon.ico"
DIST_DIR = ROOT_DIR / "dist"


def linux_audio_plugins():
    # The bundled GStreamer library looks alongside itself, outside /usr.
    multiarch = sysconfig.get_config_var("MULTIARCH") or ""
    directories = (Path("/usr/lib") / multiarch, Path("/usr/lib64"), Path("/usr/lib"))
    plugins = ("app", "audioconvert", "audioparsers", "audioresample", "autodetect", "coreelements",
               "id3demux", "mpg123", "playback", "pulseaudio", "typefindfunctions", "volume")
    for name in plugins:
        for directory in directories:
            path = directory / "gstreamer-1.0" / f"libgst{name}.so"
            if path.is_file():
                yield "--add-binary"
                yield f"{path}:gstreamer-1.0"
                break
        else:
            print(f"Warning: missing GStreamer plugin {name}, sound may be unavailable.", file=sys.stderr)


def build_appimage(executable, runtime):
    from PyQt5.QtGui import QImage

    with TemporaryDirectory() as folder:
        appdir = Path(folder) / "SnakePit.AppDir"
        appdir.mkdir()
        shutil.copy2(executable, appdir / "SnakePit")
        (appdir / "AppRun").symlink_to("SnakePit")
        icon = QImage(str(RESOURCES_DIR / "icons" / "icon.svg"))
        if not icon.save(str(appdir / "SnakePit.png")):
            raise OSError("Could not package the application icon")
        (appdir / "SnakePit.desktop").write_text(
            "[Desktop Entry]\nType=Application\nName=SnakePit\nExec=SnakePit\n"
            "Icon=SnakePit\nCategories=Game;\nTerminal=false\n", encoding="utf-8",
        )
        appdir.chmod(0o755)
        for item in appdir.iterdir():
            if not item.is_symlink():
                item.chmod(0o755 if item.name == "SnakePit" else 0o644)
        output = executable.with_name("SnakePit-x86_64.AppImage")
        command = ["appimagetool", "--no-appstream"]
        if runtime:
            command.extend(["--runtime-file", runtime])
        subprocess.run(
            [*command, appdir, output], check=True,
            env=dict(os.environ, ARCH="x86_64", APPIMAGE_EXTRACT_AND_RUN="1"),
        )
        print(f"AppImage: {output}")


def windows_version_file(work):
    from PyInstaller.utils.win32.versioninfo import (
        FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo,
    )
    if sys.version_info >= (3, 11):
        import tomllib
    else:
        import tomli as tomllib

    with (ROOT_DIR / "pyproject.toml").open("rb") as project:
        version = tomllib.load(project)["project"]["version"]
    major, minor, patch = map(int, version.split("."))
    numbers = (major, minor, patch, 0)
    strings = StringTable("040904B0", [
        StringStruct("FileDescription", "SnakePit"),
        StringStruct("ProductName", "SnakePit"),
        StringStruct("OriginalFilename", "SnakePit.exe"),
        StringStruct("FileVersion", version),
        StringStruct("ProductVersion", version),
    ])
    info = VSVersionInfo(ffi=FixedFileInfo(filevers=numbers, prodvers=numbers), kids=[
        StringFileInfo([strings]), VarFileInfo([VarStruct("Translation", [1033, 1200])]),
    ])
    work.mkdir(parents=True, exist_ok=True)
    path = work / "version.txt"
    path.write_text(str(info), encoding="utf-8")
    return path


def main():
    parser = argparse.ArgumentParser(description="Build SnakePit on the target OS")
    parser.add_argument("--appimage", action="store_true", help="Also package with appimagetool on Linux x86-64")
    parser.add_argument("--runtime-file", type=Path, help="Local AppImage runtime for offline packaging")
    parser.add_argument("--output-dir", type=Path, help="Directory for the portable build")
    args = parser.parse_args()
    linux = sys.platform == "linux"
    windows = sys.platform == "win32"
    if args.appimage and not (linux and platform.machine() == "x86_64" and shutil.which("appimagetool")):
        parser.error("--appimage requires Linux x86-64 and appimagetool on PATH")
    if args.runtime_file and not args.appimage:
        parser.error("--runtime-file requires --appimage")
    if not RESOURCES_DIR.is_dir():
        raise FileNotFoundError(f"Resources directory not found: {RESOURCES_DIR}")
    if windows and not APP_ICON.is_file():
        raise FileNotFoundError(f"Application icon not found: {APP_ICON}")

    macos = sys.platform == "darwin"
    target = f"linux-{platform.machine()}" if linux else "macos" if macos else "SnakePit"
    dist = args.output_dir.resolve() if args.output_dir else DIST_DIR / target
    work = ROOT_DIR / "build" / (f"{target}-{dist.name}" if args.output_dir else target)

    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir" if macos else "--onefile",
        *([] if linux else ["--windowed"]),
        *(["--icon", str(APP_ICON), "--version-file", str(windows_version_file(work))] if windows else []),
        "--name",
        "SnakePit",
        "--paths",
        str(SOURCE_DIR),
        "--add-data",
        f"{RESOURCES_DIR}{os.pathsep}resources",
        "--hidden-import",
        "PyQt5.QtSvg",
        *(linux_audio_plugins() if linux else []),
        "--workpath",
        str(work / "pyinstaller-work"),
        "--specpath",
        str(work),
        "--distpath",
        str(dist),
        str(ROOT_DIR / "main.py"),
    ]
    subprocess.run(command, cwd=ROOT_DIR, check=True)
    executable = dist / ("SnakePit.exe" if windows else "SnakePit.app" if macos else "SnakePit")
    print(f"Executable: {executable}")
    if args.appimage:
        build_appimage(executable, args.runtime_file)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
