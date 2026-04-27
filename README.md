## SnakePit

SnakePit is a PyQt5 desktop application for Mafia Online helper workflows, including Prefire, AntiAFK and AntiFreeze modes.

### Features

- Prefire mode
- AntiAFK mode
- AntiFreeze mode
- local portable AppData storage
- editable AntiAFK messages
- portable Windows build support

### Repository structure

```text
main.py
source/
  app.py
  core/
  ui/
  resources/
scripts/
  build_portable.py
  build_portable.bat
```

`main.py` is the root launcher. `source/app.py` contains QApplication startup logic. `source/core` and `source/ui` contain the application packages. There is intentionally no `source/snakepit` package.

### Requirements

- Windows 10/11 recommended
- Python 3.10+
- pip
- virtual environment recommended

### Installation from source

PowerShell:

```powershell
git clone https://github.com/robrob09/Snake-Pit_2026.git
cd Snake-Pit_2026
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install -e .
```

### Run from source

```powershell
python main.py
```

After `pip install -e .`:

```powershell
snakepit
```

### Local user data

When running from source, SnakePit stores user-editable data in:

```text
Snake-Pit_2026/AppData/
```

Files:

```text
AppData/
  auth.json
  settings.json
  anti_afk_messages.json
```

These files are created automatically and are intentionally ignored by git.

When running the portable exe, the same `AppData/` folder is created next to `SnakePit.exe`.

### AntiAFK messages

- default template: `source/resources/default_anti_afk_messages.json`
- editable runtime copy: `AppData/anti_afk_messages.json`
- format: JSON list of strings
- maximum string length: 255 characters

### Build portable exe

```powershell
pip install pyinstaller
python scripts/build_portable.py
```

Or:

```powershell
scripts\build_portable.bat
```

Expected result:

```text
dist/SnakePit/
  SnakePit.exe
  AppData/
```

### Development notes

- do not commit AppData/
- do not commit auth.json/settings.json
- do not commit generated anti_afk_messages.json
- root main.py is only a launcher
- application startup logic lives in source/app.py
- application packages live directly under source/
- do not create source/snakepit
- imports should use core.* and ui.*, not snakepit.*
