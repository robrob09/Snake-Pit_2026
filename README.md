## SnakePit

SnakePit is a PyQt5 desktop application for Mafia Online helper workflows, including Vote Assist, Chat Assist, AntiAFK, FindFreeze, Calc and Live log.

### Features

- Vote Assist with one target selector for immediate voting and a scheduled end-of-turn vote
- Chat Assist with boss-turn messages, police check announcements and optional partner whispers
- AntiAFK with editable messages
- FindFreeze with boss status, turn history, a summary and a copyable recipient list
- Calc with live daytime lives and confirmed departures for Twilight Alley
- Live log with highlighted public claims, an important-only filter and compact player cards
- English and Russian interface and help
- per-user data storage and CSV export
- standalone Linux x86-64 and Windows builds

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

- Linux x86-64 with a graphical session (including WSLg), or Windows 10/11
- Python 3.10+
- pip
- virtual environment recommended

### Installation from source

#### Linux and WSL

Use the Linux terminal in the project directory. Keep the environment on the Linux filesystem, separate from a Windows `.venv`. The following packages cover Qt/X11, MP3 playback and packaging on Ubuntu 22.04. On Ubuntu 24.04 and 26.04 use `libasound2t64` in place of `libasound2`.

```bash
sudo apt-get update
sudo apt-get install -y --no-install-recommends python3-venv binutils libgl1 libegl1 \
  libxcomposite1 libx11-xcb1 libxkbcommon-x11-0 libxcb-xinerama0 libxcb-icccm4 \
  libxcb-image0 libxcb-keysyms1 libxcb-render-util0 libxcb-shape0 libxcb-randr0 \
  libxcb-xfixes0 libxcb-sync1 libxcb-shm0 libxrender1 libxext6 libxi6 libsm6 \
  libfontconfig1 fonts-dejavu-core libdbus-1-3 libasound2 libpulse-mainloop-glib0 \
  gstreamer1.0-plugins-base gstreamer1.0-plugins-good gstreamer1.0-pulseaudio
python3 -m venv ~/.venvs/snakepit
source ~/.venvs/snakepit/bin/activate
python -m pip install -r requirements.txt
python main.py
```

#### Windows PowerShell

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

With an editable installation (`pip install -e .`), the console command also works outside the repository.

```powershell
snakepit
```

Click the current language flag at the top right to switch the interface and help between Russian and English. The flag also appears on the sign-in screen. The app remembers the selected language.

### Multiple windows

Choose a mode on the start screen after signing in. The **Mode** menu switches directly between modes. The **Mode** button and **Window → Choose mode** return to the start screen. **Window → New window** opens a separate mode picker. Open Vote Assist in one window and Chat Assist in another to use both. Selecting a second voting window transfers the vote controls. Chat Assist and AntiAFK share the chat slot. Transferring a slot stops the old action and returns that window to the picker. Each FindFreeze and Calc window keeps its own turn or party selection. All windows share the login, language and refresh interval. The emergency key stops actions in every window. Signing out or losing the connection returns all open windows to the sign-in page. Signing in from any window returns them all to the mode picker.

The bell to the left of the language flag plays one sound when your next party starts. It starts muted on each sign-in and applies to all open windows and modes. Use **Help → Open data folder** and replace `party-start.mp3` with your own MP3 to change the next alert. SnakePit can run without an audio backend.

### Chat Assist

Add fixed messages and start Chat Assist. It waits for a new boss turn in the log and sends at most two messages per turn. Starting during an existing boss turn waits for the next one. Messages are saved in the list and can be edited by double-clicking.

Commissioners and sergeants can enable the new-check announcement. The app compares visible roles on the game field and posts `to[Name] role` for one unambiguous new check. The optional partner whisper is enabled by default and takes priority over fixed messages. It is restricted to identified citizens, doctors, commissioners, sergeants, sheriffs, bodyguards and the boss's child. The boss's child is a city role. Other roles are excluded. If the party contains a ninja, a citizen result is too ambiguous for a partner whisper. The announced role list is checked for each party, including custom setups. When the setup is unknown and a ninja may be present, the whisper is skipped.

Templates support `{nick}`, `{role}`, `private {role}` or `private роль` for the checked player, and `private[Name] text` for an explicitly named player. Check announcements and partner whispers use the two available slots first. Fixed messages use any remaining slots in list order.

The separate replies section addresses the public speaker as `to[Name] text`. Select excluded authors from the roster before starting. Exclusions and your own display name take precedence over every kind of result.

AntiCheck starts with a silent baseline and stops when the party changes. A public result or a whisper notice can trigger one reply per author per transition. The default window is six seconds after a system warning or phase opening. The optional preceding three seconds are evaluated when the system event is received. Ordinary whispers are selected by default. A public whisper notice with a visible result after a roster nickname always qualifies. See [recognition rules and tests](docs/critical-information.md).

### FindFreeze

FindFreeze follows your current party or, outside a party, the newest running game with a boss, prioritizing games that list your nickname. Use the party list or enter a party number to open a live or archived log and choose a turn. A manual party or turn selection pauses Auto-follow until you reopen FindFreeze. The second copy button copies only current candidate addresses, for example `to[Player 1] to[Player 2]`.

### Vote Assist

Choose a single target, repeat, or queue targets for specific turns. The list offers day and the night actions available to your role. **Auto vote** waits for an eligible turn. **Finish off** schedules one vote near the end of the current open turn. Stop cancels the active action. Stop-list protection starts off for every role and can be enabled separately on each mode card.

The five day modes watch new log entries until you act or the day ends. **Anti-finish** tries to save the selected player by tying the score. **Auto reply** answers a vote against you. **Follow a player** copies a selected player's next vote. **Vote with others** votes for your chosen target as soon as someone else votes for them after activation. **Jail together** waits for the deciding vote on the target while the form is open. See [Примеры голосования и защита целей](docs/vote-assist.md).

The app reads the day length from the log. Boss turns last 60 seconds and other night turns last 120 seconds. If the tracker misses the opening, it estimates the start from the log and marks the scheduled time as approximate. The offset ranges from −5000 to +5000 ms in 20 ms scroll steps. **Reset time** or reopening the mode restores the automatic offset of −2000 ms. Estimated starts get one more second of lead time. A warning about a later manual offset leaves your setting unchanged. The Finish off card shows the result or the reason for cancellation.

After the automatic send time, **Finish now** is available until the expected end of an open day if the target is selectable and there is no active plan. It requires an explicit click and fresh checks of both the form and the log. An expired plan cannot trigger an immediate vote.

**Auto reply** can be armed before the first day or between days. It watches just the next day of this party, including attacks in the first poll. If the form still shows night, the existing reader requests a fresh day form immediately. The boss’s child is a city role and is exempt from stop-list entries. Finish off labels chat-based results separately from visible roles.

In Twilight Alley, a player awaiting jail at zero reputation can still cast a day vote while the form is open. Vote Assist counts those voters and lets you follow their votes. It excludes them as targets. Confirmed departures, freezes and a vote already cast still prevent sending.

The game status shows the round-trip time of the presence request through the response headers. FinishOff measures the start between the last log poll without the system announcement and the first with it, using a monotonic clock. If monitoring starts after the announcement, FinishOff can estimate the start from the time printed in the log. The scheduler adds the turn length and selected offset, then subtracts half the round-trip time of the fresh form to estimate outbound latency. The polling interval and asymmetric network delays limit the precision of the server-side event time. The scheduled time is shown in the local time zone. The log and a fresh action form must confirm the same open turn before sending.

The form, presence and live HTML log use independent connections with one request in flight per background poller. The background form refresh for targets and personal role status follows the shared refresh interval with a minimum of one second. Active Prefire can reuse a recent form and its connection. FinishOff checks the form on the connection it will use to send. The account shares a cooldown across endpoints when the site responds with a rate limit or service outage.

### Calc

Open **Mode → Calc** to watch a Twilight Alley party. Calc follows your current Twilight game, the newest active one with your displayed nickname or passport, or the newest active Twilight game, in that order. Select a party from the list or enter its number and confirm with Enter or ✓. That choice stays open after the party ends. Reopen Calc to resume automatic selection. The picker is blank when no current party is available. The log refresh uses the shared app setting with a 200 ms default.

Starting daytime lives are 20 for 6–8 players, 25 for 9–11 and 30 for 12–22. Players who have left play move below active players. Bold italic text marks players awaiting jail or who have left play. Personal marks are available only in the live log. Jail, timeout and death replace the number with a status symbol. Revealed roles appear between the nickname and the lives or status symbol.

### Live log

Open **Mode → Live log** to follow a public log on any street. **Automatic selection** switches to your newest active party as soon as it starts, even if another game is open. Use the party list, number or log link to pin a game. The roster shows player states and revealed roles with optional freeze indicators and Twilight Alley daytime lives. Filter the roster by nicknames or aliases separated by commas. The feed follows updates at the bottom and offers a jump back to new messages while you read history. Important public statements have a red background. **Only important** hides other rows and continues to follow updates. Logs open at the newest message, including finished games.

### Local user data

Use **Help → Open data folder** in any window, including the sign-in screen. Source and standalone installs share a per-user folder selected by Qt. The defaults are shown below.

| Platform | Data folder |
| --- | --- |
| Linux / WSL | `$XDG_DATA_HOME/SnakePit` or `~/.local/share/SnakePit` |
| Windows | `%LOCALAPPDATA%\SnakePit` |
| macOS | `~/Library/Application Support/SnakePit` |

For the first upgrade, close older copies and launch the new executable alongside the old `AppData` folder. A source launch checks the project root. SnakePit copies missing `settings.json`, `auth.json`, `anti_afk_messages.json`, `party-start.mp3` and `turn_timeouts_live.csv` once. The originals and any existing destination files stay intact. If both journals exist, the earlier copy remains in the old folder. Developer archives and unrelated files stay there too. Future upgrades only require replacing the executable.

Keep both data folders private. **Remember me** stores credentials in plain text in `auth.json`. To share timing data, use **Help → Export logs** and choose a different CSV file. The export contains exactly the committed CSV snapshot, including its original line endings. Another window or process can keep logging during the export.

`turn_timeouts_live.csv` records timer expiries where the app observed both the opening and closing during play. Closing time comes from the warning or, for night turns that end directly, from the transition in the log. `offset_ms` is the estimated start plus the turn length minus the estimated closing time. A positive offset means the closing event arrived ahead of the nominal deadline. Both estimates use the midpoint between adjacent HTTP polls after correcting for half their round-trip time. `offset_min_ms` and `offset_max_ms` show the range allowed by the polling and response times. The recorded precision is one millisecond, with uncertainty determined by the actual poll gap and the network.

The app writes daytime rows after it confirms the timer expired. It writes night rows after the final log reveals actions hidden during play. If the mafia closes the turn early, a doctor or maniac who missed the turn does not produce a timeout row.

### AntiAFK messages

- default template: `source/resources/default_anti_afk_messages.json`
- editable runtime copy in the data folder under `anti_afk_messages.json`
- format: JSON list of strings
- maximum string length: 255 characters

### Build a standalone executable

Build on the target OS. On Linux, use the oldest distribution you intend to support because PyInstaller depends on the system glibc. The Linux workflow uses Ubuntu 22.04. Activate the environment from the installation step first.

```bash
python -m pip install pyinstaller==6.22.3
XDG_DATA_HOME="$(mktemp -d)" QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests
python scripts/build_portable.py
./dist/linux-x86_64/SnakePit --smoke-test
./dist/linux-x86_64/SnakePit
```

The Linux smoke test uses temporary data, opens the sign-in screen and four modes offline, tests the bundled chime and exits. Set `QT_QPA_PLATFORM=offscreen` for headless use. For interactive use, run in a graphical session. In WSL, check that `DISPLAY` and `PULSE_SERVER` are set by WSLg.

For an optional AppImage, put `appimagetool` on `PATH` and run the following commands. Add `--runtime-file /path/to/runtime-x86_64` to build with a local runtime. Without FUSE use `APPIMAGE_EXTRACT_AND_RUN=1` when launching the AppImage.

```bash
python scripts/build_portable.py --appimage
./dist/linux-x86_64/SnakePit-x86_64.AppImage --smoke-test
```

On Windows the output is `dist\SnakePit\SnakePit.exe`.

```powershell
python -m pip install pyinstaller==6.22.3
python scripts/build_portable.py
```

The Windows batch launcher runs the same build.

```powershell
scripts\build_portable.bat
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
