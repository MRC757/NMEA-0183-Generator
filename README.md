# NMEA Tool

A bidirectional NMEA 0183 simulator, sender, and monitor for Windows 10/11.
Sends and receives over multiple simultaneous COM ports (USB-to-serial) and
UDP endpoints (Perle UDP-to-Serial and network devices).

Distributed as a portable folder (`NMEA_Tool\NMEA_Tool.exe` plus its support
files) — no Python or dependencies required on the target machine.

Output follows the **NMEA 0183 version 2.3** sentence layouts (see
[NMEA 0183 Version](#nmea-0183-version)).

<img width="1800" height="1255" alt="NMEA1" src="https://github.com/user-attachments/assets/840132ee-d3ec-47e8-9621-67b20aa8526d" />
<img width="1804" height="1249" alt="NMEA2" src="https://github.com/user-attachments/assets/962c86d5-3d55-4e4d-a250-bedc502317b9" />

---

## Features

| Feature | Detail |
|---|---|
| **Full NMEA 0183 sentence set** | All standard sentences with named fields + custom/proprietary sentences |
| **Custom Sentence Editor** | Visual field builder, import from raw sentence, live preview, drag-to-reorder |
| **Multiple COM ports** | Simultaneous bidirectional I/O, configurable baud/parity/stop bits |
| **Multiple UDP endpoints** | Perle UDP-to-Serial, broadcast, unicast — send and/or receive per endpoint |
| **Per-sentence TX rates** | Independent Hz setting per sentence (0.1–100 Hz, 5ms scheduler resolution) |
| **Output routing** | Assign each sentence to any combination of COM and UDP outputs |
| **Live monitor** | Colour-coded TX / RX / parsed fields / errors — filterable, pausable, saveable |
| **Dark mode** | Full Fusion dark palette |
| **System tray** | Optional: the close button can keep the app running in the tray (View → Minimize to Tray on Close). Double-click the tray icon to restore |
| **Configuration files** | File → Open / Save / Save As / Open Recent; save setups anywhere and switch between them. The last-used file reopens at launch (default: `%USERPROFILE%\.nmea_tool\nmea_tool_config.json`) |
| **Computer clock time** | GGA, RMC, GLL, ZDA and other time-bearing sentences take UTC time/date from the PC clock (per-sentence toggle on the Fields tab) |
| **Zero end-user install** | Portable folder built with PyInstaller — unzip and run |

---

## Project Structure

```
nmea_tool/
│
├── main.py                          Entry point
├── requirements.txt                 Development dependencies
├── pytest.ini                       Test configuration
├── .gitignore
│
├── .vscode/
│   ├── settings.json                Python interpreter, formatter, paths
│   ├── launch.json                  Debug configs (app, tests, editor standalone)
│   ├── tasks.json                   Run / build / test tasks (Ctrl+Shift+B)
│   └── extensions.json              Recommended extensions
│
├── config/
│   └── app_config.py                Persistent JSON config — all dataclasses
│
├── core/
│   ├── engine.py                    Central controller, Qt signal bridge
│   ├── nmea_parser.py               Encode / decode / checksum (zero deps)
│   ├── nmea_sentences.py            Full standard sentence + field definitions
│   ├── nmea_time.py                 Fills time/date fields from the PC clock
│   ├── com_port_manager.py          Multi-port COM I/O (pyserial + threading)
│   ├── udp_manager.py               Multi-endpoint UDP I/O (socket + threading)
│   └── scheduler.py                 Per-sentence rate scheduler (5ms tick)
│
├── ui/
│   ├── main_window.py               Tabbed window, menu, system tray
│   ├── dialogs/
│   │   └── custom_sentence_editor.py   Custom / proprietary sentence builder
│   └── tabs/
│       ├── connections_tab.py       COM port + UDP endpoint configuration
│       ├── sentences_tab.py         Enable sentences, set rates, route outputs
│       ├── fields_tab.py            Edit field values, custom templates
│       └── monitor_tab.py           Live colour-coded NMEA monitor
│
├── utils/
│   └── theme.py                     Light / dark Fusion theme
│
├── nmea_tool.spec                   PyInstaller build definition
├── version_info.txt                 Windows EXE version resource
│
├── resources/                       Icons and assets (add app.ico here)
│
└── tests/
    ├── run_editor_standalone.py     Launch Custom Sentence Editor without full app
    ├── test_nmea_parser.py          Unit tests — parser, checksum, build/parse
    ├── test_clock_and_config.py     Unit tests — PC clock fields, config files
    └── test_custom_sentence_editor.py  Unit tests — editor dialog logic
```

---

## Quick Start (Development)

### 1. Prerequisites

- Python 3.11+ (https://www.python.org/downloads/)
- VS Code (https://code.visualstudio.com/)

### 2. Clone / download the project

```
git clone <repo-url>
cd nmea_tool
```

### 3. Open in VS Code

```
code .
```

VS Code will prompt you to install recommended extensions — accept.

### 4. Create a virtual environment

Press `Ctrl+Shift+B` and choose **🏗 Create Virtual Environment**, or run:

```bat
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

### 5. Run the app

Press `F5` (Run NMEA Tool) or `Ctrl+Shift+B` → **▶ Run App**.

---

## Running Tests

```bat
python -m pytest tests/ -v
```

Or press `Ctrl+Shift+B` → **🧪 Run Tests**.

To test just the parser (no display needed):
```bat
python -m pytest tests/test_nmea_parser.py -v
```

To launch the Custom Sentence Editor standalone (useful for UI iteration):
```bat
python tests/run_editor_standalone.py
```

---

## Building the Portable EXE

Run on your Windows development machine (with the virtual environment active):

```bat
python -m PyInstaller nmea_tool.spec --clean
```

Output: `dist\NMEA_Tool\` (run `NMEA_Tool.exe` inside it).

Zip the whole `dist\NMEA_Tool\` folder and copy it to any Windows 10/11
machine — no Python, no pip, no installs of any kind required there.

---

## Using the App

### Configuration files

| Menu item | Shortcut | What it does |
|---|---|---|
| **File → Open Configuration...** | Ctrl+O | Load a saved setup. If the current one has unsaved changes you are asked to save, discard, or cancel |
| **File → Open Recent** | | The last 8 configuration files |
| **File → Save Configuration** | Ctrl+S | Save to the file named in the window title |
| **File → Save Configuration As...** | Ctrl+Shift+S | Choose a folder and file name |

The app reopens the last-used file at launch. Quitting (File → Exit, or the
tray menu's Quit) also saves to the current file.

### Connections tab

Adding, removing and editing COM ports or UDP endpoints changes the tables
only — the status line shows *"Changes not applied"* until you press
**Apply Changes**, which saves them to the configuration and reconnects.
Saving the file also stores what the tables show, even without Apply.

To remove a row, click its row number or any field in it, then press
**− Remove Selected**.

### Computer clock

Every standard sentence with a UTC time field (GGA, RMC, GLL, GNS, ZDA, GBS,
BWC, TLL) sends the PC's current UTC time. RMC also gets the date; ZDA gets
day, month, year and the PC's time zone, using the IEC 61162-1 sign
convention: the value added to local time to obtain UTC (e.g. `05,00` for US
Eastern Standard Time, `08,00` for Pacific, `-05,30` for India). Untick **Use computer clock** on the
Fields tab to send the typed values instead. Custom sentences are sent
exactly as written.

### Close button and system tray

**View → Minimize to Tray on Close** (on by default) makes the window close
button hide the app to the system tray, where it keeps sending. Turn it off to
have the close button quit the program. This preference applies to the app,
not to individual configuration files.

---

## NMEA 0183 Version

Sentences are generated with the **NMEA 0183 version 2.3** field layouts:

- RMC, GLL, VTG, XTE, BWC and APB include the **mode indicator** field that
  version 2.3 added (A = autonomous, D = differential, E = estimated, ...).
- GSA, GSV, RMC and GNS do **not** include the fields added in **version 4.10**
  (GNSS system ID, signal ID, navigational status), so a strict 4.10/4.11
  parser that requires them may flag these sentences.
- TTM uses the pre-3.0 layout (13 fields, without UTC time and acquisition
  type).
- The AIS sentences VDM and VDO are passed through as you enter them.

Receivers that expect version 3.x or 4.x accept the 2.3 layouts in
practice, because the newer versions only add fields at the end. Very old 2.0/2.1
receivers usually ignore the extra mode-indicator field.

Physical layer: the default 4800 baud, 8-N-1 matches standard NMEA 0183;
38400 baud is available for NMEA 0183-HS / AIS. RS-422 vs RS-232 signalling
is set by your serial adapter, not by this program.

---

## Custom Sentence Editor

The Custom Sentence Editor (`ui/dialogs/custom_sentence_editor.py`) is a
standalone dialog for building proprietary and non-standard NMEA sentences.

### Opening it

- **Sentences tab → "+ Add Custom Sentence"** — opens a blank editor
- **Sentences tab → "✏ Edit Custom..."** — opens editor pre-populated with
  the selected custom sentence

### Features

| Section | What it does |
|---|---|
| **Sentence Identity** | Set Talker ID (dropdown + editable) and Sentence ID |
| **Import** | Paste any captured `$...` sentence — auto-populates fields |
| **Fields table** | Add / remove / duplicate / reorder fields via buttons or drag-and-drop |
| **Field attributes** | Name, description, type (Text / Numeric / Choice), default value, units |
| **Choices** | For Choice type fields, enter pipe-separated valid values: `N\|S` or `A\|D\|E\|M\|S\|N` |
| **Live Preview** | Full sentence string with auto-calculated checksum, updated on every keystroke |
| **Validation** | Warns if sentence exceeds 82-char NMEA limit, or Sentence ID is invalid |
| **Copy** | One-click copy of the preview sentence to clipboard |

### Programmatic use

```python
from ui.dialogs.custom_sentence_editor import CustomSentenceEditor
from PySide6.QtWidgets import QDialog

editor = CustomSentenceEditor(parent=self)

# To pre-populate from an existing config:
editor = CustomSentenceEditor(parent=self, cfg=existing_nmea_sentence_config)

if editor.exec() == QDialog.DialogCode.Accepted:
    cfg = editor.result_config()   # Returns NmeaSentenceConfig
    # cfg.is_custom == True
    # cfg.custom_template == "PGRME,3.0,M,4.0,M,5.0,M"
    # cfg.fields == {"field_01": "3.0", "field_02": "M", ...}
```

---

## Adding a New Standard Sentence

1. Open `core/nmea_sentences.py`
2. Add a `NmeaSentenceDef(...)` entry with `NmeaFieldDef` entries for each field
3. Add the sentence to the correct category — it appears automatically in the UI tree

Optionally add a parser:

1. Open `core/nmea_parser.py`
2. Add a `parse_xxx(fields)` function
3. Register it in the `PARSERS` dict

---

## Architecture

### Threading model

```
Main thread (Qt event loop)
    │
    ├── NmeaEngine (QObject)
    │       │  owns:
    │       ├── ComPortManager
    │       │       └── [thread per COM port]  reads/writes serial
    │       ├── UdpManager
    │       │       └── [thread per UDP endpoint]  recvfrom loop
    │       └── Scheduler
    │               └── [one background thread]  5ms tick, fires sentences
    │
    └── UI (MainWindow, tabs, dialogs)
            Receives data via Qt signals — always on the main thread
```

All I/O threads post data back to the UI via `NmeaEngine`'s Qt signals
(`sentence_sent`, `sentence_received`, `sentence_parsed`, `error_occurred`).
This guarantees thread-safe UI updates without manual locking in the UI layer.

Rules that keep the threads from interfering:

- **Serial writes are serialised per port.** The scheduler thread and the UI
  thread ("Send Now") can both send; `ComPortManager` holds a per-port write
  lock so bytes from two sentences never interleave.
- **Sentence configs are replaced, not mutated.** The scheduler thread reads
  `NmeaSentenceConfig` objects while the UI edits them. UI code assigns a new
  dict (`cfg.fields = {**cfg.fields, name: value}`) rather than editing in
  place, and `NmeaEngine.build_raw()` reads each attribute once.
- **Worker callbacks reach the UI through signals.** E.g. baud-rate detection
  emits `ConnectionsTab._baud_detected`, which Qt delivers on the UI thread.
  Don't use `QTimer.singleShot` from a plain Python thread — it has no Qt
  event loop, so the timer may never fire.

### Config flow

```
AppState (~/.nmea_tool/app_state.json)
    └── last-used config path, recent files, close-to-tray preference

AppConfig (any .json file the user picks)
    └── loaded at startup (last-used file) or via File → Open
    └── File → Open rebuilds the engine and all tabs around the new config
    └── updated live as user changes settings (Connections: on Apply / save)
    └── saved on Ctrl+S / Save As, or when quitting
```

### Sentence lifecycle (outbound)

```
User configures sentence in SentencesTab + FieldsTab
    → NmeaSentenceConfig stored in AppConfig.sentences
    → ScheduledSentence registered with Scheduler
    → Scheduler fires at rate_hz
    → build_fn() → NmeaEngine.build_raw(): fills clock fields (nmea_time),
      then nmea_parser.build_sentence() or build_custom_sentence()
    → NmeaEngine._dispatch() routes to ComPortManager.send() or UdpManager.send()
    → sentence_sent signal → MonitorTab.on_sentence_sent()
```

---

## Configuration File

By default settings are saved to
`%USERPROFILE%\.nmea_tool\nmea_tool_config.json`; use **File → Save
Configuration As...** to keep setups anywhere else. Files are human-readable
JSON, and settings a file doesn't contain fall back to defaults, so older
files still open.

`%USERPROFILE%\.nmea_tool\app_state.json` remembers the last-used file, the
recent-files list and the close-to-tray preference.

To reset to defaults, delete those two files or use:
`Ctrl+Shift+B` → **🗑 Clear Config File**

---

## Dependencies

| Package | Version | Purpose | End-user install? |
|---|---|---|---|
| PySide6 | ≥6.6 | Qt UI framework | ❌ Bundled by PyInstaller |
| pyserial | ≥3.5 | COM port access | ❌ Bundled by PyInstaller |
| PyInstaller | ≥6.0 | Build EXE | Developer only |
| pytest | ≥8.0 | Testing | Developer only |

Standard library used for UDP (`socket`), threading (`threading`),
config (`json`), and scheduling (`time`) — zero additional installs.

---

## License

MIT — see [LICENSE](LICENSE).
