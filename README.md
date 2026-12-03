## SnakePit

SnakePit is a PyQt5 desktop application for Mafia Online helper workflows, including Prefire, FinishOff, AntiAFK, AntiFreeze, FindFreeze and Calc modes.

### Features

- Prefire mode
- FinishOff mode for a single vote near the end of the current day
- AntiAFK mode
- AntiFreeze mode
- FindFreeze mode with live boss status, freeze candidates and turn history
- Calc mode with live daytime lives and confirmed departures for Twilight Alley
- English and Russian interface and help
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

Click the current language flag at the top right to switch the interface and help between Russian and English. The flag also appears on the sign-in screen. The app remembers the selected language.

### Multiple windows

Use **Modes → Open in new window** to keep your current mode open while using another one. Prefire, FinishOff, AntiAFK and AntiFreeze each have one window per session. A disabled entry shows which mode is already open. Each FindFreeze and Calc window has its own turn or party selection. All windows share the login, language and refresh interval. The emergency key stops actions in all windows, and signing out closes the extra windows.

### FinishOff

Open **Modes → FinishOff** during a game day, choose a target, and press **Start** to schedule a vote. The time offset ranges from −5000 to +5000 ms and scrolls in 20 ms steps. The default is −2000 ms for a day observed from the start and −3000 ms when the start is estimated from the log. A manual offset stays in effect while the mode is open. **Reset offset** or reopening the mode restores automatic selection.

The game status shows the HTTP round-trip time in every mode. FinishOff uses the latest opening event and accounts for both the log's arrival and the outgoing vote. The scheduled time is shown in the local time zone. A fresh log and vote form must confirm the same open day before the vote is sent. The result belongs to that party and day and clears when the next day starts.

### Calc

Open **Modes → Calc** to watch a Twilight Alley party. Calc follows your current Twilight game, the newest active one with your displayed nickname or passport, or the newest active Twilight game, in that order. Select a party from the list or enter its number and confirm with Enter or ✓. That choice stays open after the party ends. Reopen Calc to resume automatic selection. The picker is blank when no current party is available. The log refresh uses the shared app setting with a 200 ms default.

Starting daytime lives are 20 for 6–8 players, 25 for 9–11 and 30 for 12–22. Bold italic text marks players awaiting jail or who have left play. Jail, timeout and death replace the number with a status symbol. Revealed roles appear between the nickname and the lives or status symbol.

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
  turn_timeouts.csv
```

These files are created automatically and are intentionally ignored by git.

When running the portable exe, the same `AppData/` folder is created next to `SnakePit.exe`.

`turn_timeouts.csv` records day and night phases that reach their timer in parties you play. Each row has the party number, the turn and phase, the opening and closing clocks, the expected duration, and the difference in milliseconds. The `evidence` column shows whether the closing time came from a server warning or a timed transition into the next phase. The clocks use the server log's `MM:SS` format and one-second precision. In the archive, timer warnings commonly arrive one or two seconds before the listed duration.

Early endings, automatic nights, and closures that coincide with a potentially decisive action are skipped. The app records daytime rows after the closure is confirmed. Nighttime rows use the full final log, which exposes night actions that may be hidden during play.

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

### Parser verification

Run the offline tests with `python -m unittest discover -s tests`. The [log parser report](docs/log-parser.md) describes corpus download and verification, the game rules used by the parser, and the turn timer design.
