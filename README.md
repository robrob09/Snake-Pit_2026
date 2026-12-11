## SnakePit

SnakePit is a PyQt5 desktop application for Mafia Online helper workflows, including Prefire, FinishOff, AntiAFK, AntiFreeze, FindFreeze and Calc modes.

### Features

- Prefire mode
- FinishOff mode for one action near the end of the current day or night turn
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

Choose a mode on the start screen after signing in. The **Mode** menu switches directly between modes. The **Mode** button and **Window → Choose mode** return to the start screen. **Window → New window** opens a separate mode picker. Selecting Prefire, FinishOff, AntiAFK or AntiFreeze in another window stops the previous game mode and returns that window to the picker. Each FindFreeze and Calc window keeps its own turn or party selection. All windows share the login, language and refresh interval. The emergency key stops the running action. Signing out or losing the connection returns all open windows to the sign-in page. Signing in from any window returns them all to the mode picker.

The bell to the left of the language flag plays one sound when your next party starts. It starts muted on each sign-in and applies to all open windows and modes. SnakePit creates `AppData/party-start.mp3` with a quiet default chime. Replace that file with your own MP3 to use it for the next alert.

AntiFreeze pauses message sending on the square and resumes in your next party. FindFreeze follows your current party or, outside a party, the newest running game with a boss, prioritizing games that list your nickname. Use the party list or enter a party number to open a live or archived log and choose a turn. A manual party or turn selection pauses Auto-follow until you reopen FindFreeze. In automatic mode, Calc switches to your next Twilight party and can keep displaying the previous one while it is still listed.

### FinishOff

Open **Mode → FinishOff** when a game action is available, choose a target, and press **Start**. The app takes the day length from the log, uses 60 seconds for the boss turn and uses 120 seconds for other night turns. Once you act, the controls close until your next available turn. If the tracker misses the opening, it estimates the start from the log and marks the scheduled time as approximate. The offset ranges from −5000 to +5000 ms in 20 ms scroll steps. **Reset offset** or reopening the mode restores −2000 ms for an observed start and −3000 ms for an estimated start.

The game status shows the round-trip time of the presence request through the response headers. FinishOff measures the start between the last poll without the announcement and the first poll with it, using a monotonic clock. If a daytime turn label is observed live before the announcement, it supplies an approximate start until the announcement is confirmed. The scheduler adds the turn length and selected offset, then subtracts half the round-trip time of the fresh form to estimate outbound latency. The polling interval and asymmetric network delays limit the precision of the server-side event time. The scheduled time is shown in the local time zone. The log and a fresh action form must confirm the same open turn before sending.

The game form, presence and live HTML log use independent connections. Each background poller has at most one request in flight. Prefire can reuse a fresh form and its connection from the background poll. FinishOff checks the form on the connection it will use to send. The account shares a cooldown across endpoints when the site responds with a rate limit or service outage.

### Calc

Open **Mode → Calc** to watch a Twilight Alley party. Calc follows your current Twilight game, the newest active one with your displayed nickname or passport, or the newest active Twilight game, in that order. Select a party from the list or enter its number and confirm with Enter or ✓. That choice stays open after the party ends. Reopen Calc to resume automatic selection. The picker is blank when no current party is available. The log refresh uses the shared app setting with a 200 ms default.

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
  party-start.mp3
  turn_timeouts_live.csv
  turn_openings_live.csv
```

These files are created automatically and are intentionally ignored by git.

When running the portable exe, the same `AppData/` folder is created next to `SnakePit.exe`.

`turn_timeouts_live.csv` records timer expiries where the app observed both the opening and closing during play. Closing time comes from the warning or, for night turns that end directly, from the transition in the log. `offset_ms` is the estimated start plus the turn length minus the estimated closing time. A positive offset means the closing event arrived ahead of the nominal deadline. Both estimates use the midpoint between adjacent HTTP polls after correcting for half their round-trip time. `offset_min_ms` and `offset_max_ms` show the range allowed by the polling and response times. The recorded precision is one millisecond, with uncertainty determined by the actual poll gap and the network.

The app writes daytime rows after it confirms the timer expired. It writes night rows after the final log reveals actions hidden during play. If the mafia closes the turn early, a doctor or maniac who missed the turn does not produce a timeout row.

`turn_openings_live.csv` pairs the first live appearance of `label-success` for a numbered day with the appearance of enabled buttons in the daytime voting form. A positive `buttons_minus_label_ms` means the buttons appeared later. `delta_min_ms` and `delta_max_ms` bound the difference using the request and response times of both polls. A range that includes zero leaves the order uncertain. The row also records both round-trip times, both polling gaps and whether the announcement was already present when the label was first seen. Each party and day has one row. Both appearances must be bracketed by successful polls and their estimates must be within ten seconds to associate a form with a numbered day.

When a freeze or another restriction could affect voting, the player's own role icon must show them alive and unfrozen across the opening. The journal skips a return to voting after a personal restriction during the opening window.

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
