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
| **Ship simulator on a map** | Built-in North America map with major rivers (no download). Click to lay waypoints; a simulated ship sails them with realistic turns and drives position, heading, speed and depth sentences |
| **Encrypted AIS (USCG EAIS)** | Contacts can be sent as USCG Encrypted AIS Blue Force Tracking (EAIS IDD v1.0: message 8, FID 56/57, AES-128); encrypted text messages (FID 55); AES-128 key manager |
| **Simulated AIS traffic** | Add moored, anchored and moving AIS contacts on the map, or N random contacts within 20 NM; sends `!AIVDM` messages 1, 5, 18 and 24 at realistic ITU-R M.1371 rates |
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
│   ├── ship_sim.py                  Simulated ship: route following, turns, NMEA fields
│   ├── gnss_sim.py                  Simulated satellites so GGA, GSA and GSV agree
│   ├── ais.py                       AIS message encoding (types 1, 5, 18, 24) to !AIVDM
│   ├── ais_sim.py                   Simulated AIS contacts, random traffic, report schedule
│   ├── ais_crypto.py                EAIS crypto: AES-128-ECB, keys
│   ├── transponder.py               Emulated EAIS transponder: replies to ECDIS queries (ACA, SSD, VSD, STEDS)
│   ├── eais.py                      USCG EAIS v1.0: message 8 FID 56/57, text FID 55; encode/decode
│   ├── water_mask.py                Land/water test used to place random contacts
│   ├── map_data.py                  Bundled map file format, Mercator projection, loader
│   ├── com_port_manager.py          Multi-port COM I/O (pyserial + threading)
│   ├── udp_manager.py               Multi-endpoint UDP I/O (socket + threading)
│   └── scheduler.py                 Per-sentence rate scheduler (5ms tick)
│
├── ui/
│   ├── main_window.py               Tabbed window, menu, system tray
│   ├── dialogs/
│   │   ├── custom_sentence_editor.py   Custom / proprietary sentence builder
│   │   ├── ais_contact_dialog.py    Add / edit an AIS contact
│   │   ├── ais_keys_dialog.py       EAIS AES-128 key manager
│   │   ├── eais_text_dialog.py      Send an EAIS encrypted text message
│   │   ├── transponder_dialog.py    Emulated transponder settings
│   ├── widgets/
│   │   └── map_view.py              Zoomable map, waypoints, ship symbol
│   └── tabs/
│       ├── connections_tab.py       COM port + UDP endpoint configuration
│       ├── sentences_tab.py         Enable sentences, set rates, route outputs
│       ├── fields_tab.py            Edit field values, custom templates
│       ├── map_tab.py               Map, route editing, ship controls
│       └── monitor_tab.py           Live colour-coded NMEA monitor
│
├── utils/
│   └── theme.py                     Light / dark Fusion theme
│
├── nmea_tool.spec                   PyInstaller build definition
├── version_info.txt                 Windows EXE version resource
│
├── resources/
│   └── map/north_america.bin        Bundled base map (built from Natural Earth)
│
├── tools/
│   ├── build_map_data.py            Developer tool that rebuilds the bundled map
│   └── package_release.py           Checks the version and zips a built release
│
└── tests/
    ├── run_editor_standalone.py     Launch Custom Sentence Editor without full app
    ├── test_nmea_parser.py          Unit tests — parser, checksum, build/parse
    ├── test_clock_and_config.py     Unit tests — PC clock fields, config files
    ├── test_ship_sim.py             Unit tests — ship navigation, turns, NMEA fields
    ├── test_ais.py                  Unit tests — AIS encoding, contacts, random traffic
    ├── test_transponder.py          Tests — transponder replies and settings, over UDP
    ├── test_ais_crypto.py           Unit tests — USCG EAIS crypto, messages, rates
    ├── test_gnss_sim.py             Unit tests — simulated satellites, GSA/GSV
    ├── test_host_check.py           Unit tests — host address checks on Apply
    ├── test_quit_prompt.py          UI tests — save-on-quit prompt, window geometry
    ├── test_monitor_tab.py          UI tests — monitor batching
    ├── test_sentence_defs.py        Unit tests — sentence definitions and defaults
    ├── test_udp_endpoints.py        Tests — UDP send/receive, Listen Port, exclusive ports
    ├── test_connections_tab.py      UI tests — connection table editing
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
python -m PyInstaller nmea_tool.spec --clean --noconfirm
python tools/package_release.py
```

Output: `dist\NMEA_Tool\` (run `NMEA_Tool.exe` inside it) and
`dist\NMEA_Tool_v<version>_Windows_x64.zip`. Copy the zip to any Windows
10/11 machine and unzip it — no Python, no pip, no installs of any kind
required there. The build leaves out Qt components the app doesn't use (QML/
Quick, PDF, network/TLS), keeping it around 105 MB.

`tools/package_release.py` checks that `main.py` and `version_info.txt` carry
the same version, then zips the build (`--check-only` just compares versions).

### Building and releasing on GitHub

The **Build** workflow (`.github/workflows/build.yml`) runs the tests, builds
the app with PyInstaller, checks it starts, and zips it:

- **Actions → Build → Run workflow** builds from `main`; download the zip from
  the run's *Artifacts*.
- **Pushing a version tag** publishes a GitHub Release with the zip:

  ```bat
  rem bump the version in main.py and version_info.txt, commit, then:
  git tag -a v1.2.0 -m "NMEA Tool v1.2.0"
  git push origin v1.2.0
  ```

  The workflow refuses to release if the tag doesn't match the version in
  `main.py` and `version_info.txt`.

The **Tests** workflow runs the test suite on every push and pull request.

---

## Using the App

### Configuration files

| Menu item | Shortcut | What it does |
|---|---|---|
| **File → Open Configuration...** | Ctrl+O | Load a saved setup. If the current one has unsaved changes you are asked to save, discard, or cancel |
| **File → Open Recent** | | The last 8 configuration files |
| **File → Save Configuration** | Ctrl+S | Save to the file named in the window title |
| **File → Save Configuration As...** | Ctrl+Shift+S | Choose a folder and file name |

The app reopens the last-used file at launch. When you quit (File → Exit,
the tray menu's Quit, or the close button when not minimizing to the tray)
with unsaved changes, you're asked to **Save**, **Discard** or **Cancel**;
without changes, the configuration file isn't touched. Window size and
position are remembered separately in `app_state.json`.

### Connections tab

Adding, removing and editing COM ports or UDP endpoints changes the tables
only — the status line shows *"Changes not applied"* until you press
**Apply Changes**, which saves them to the configuration and reconnects.
Saving the file also stores what the tables show, even without Apply.

To remove a row, click its row number or any field in it, then press
**− Remove Selected**.

**Host / IP** is checked as you type: an invalid address (for example
`192.168..61`) turns the field red. **Apply Changes** refuses to apply while an
enabled endpoint's host is invalid or can't be found, and lists the problems.
An endpoint whose host can't be resolved shows red, not green, with the reason
in the Monitor.

UDP endpoints are **send-only by default**. To receive from a device, tick
**Receive**; it listens on the **Listen Port** (`same` = the Remote Port).
Ports are bound exclusively, so this program never silently shares a port
with another program on the PC.

### ECDIS on the same PC

Install the **Windows Loopback Adapter** and give it a fixed IP address, then
treat the ECDIS like any other network device. No special setting is needed:

- Add a UDP endpoint with **Host / IP** = the address the ECDIS listens on and
  **Remote Port** = the port it reads NMEA/AIS from.
- If the ECDIS sends back to a different port (an ECDIS "in/out ports"
  setting such as 6142/6102), tick **Receive** and set **Listen Port** to the
  port it sends to.
- Route sentences (Routing tab) and AIS (Map → AIS → *Send AIS to*) to that
  endpoint.

Ports are still bound exclusively: if both programs try to use the same
port, the Monitor shows an error instead of the data being split between them.

### Simulated satellites (GGA, GSA, GSV agree)

GSA and GSV are generated from a simulated GPS constellation (option
**Simulated satellites** on the Fields tab, on by default):

- The number of satellites used and the HDOP come from the **GGA** sentence's
  *Number of Satellites* and *HDOP* fields (or GNS if there is no GGA;
  defaults 8 and 1.0). Edit them there and GSA/GSV follow.
- **GSA** lists exactly those satellites (up to its 12 slots) as used, with
  the same HDOP, VDOP ≈ 1.4 × HDOP and PDOP = √(HDOP² + VDOP²); the fix mode
  is 3D with 4 or more satellites.
- **GSV** shows the used satellites plus three low ones that are in view but
  not used, four per sentence, sent as as many GSV sentences as needed (each
  its own datagram and Monitor line). Elevations and azimuths drift slowly
  with the PC clock.

Untick the option to send typed values instead. GSV now has fields for all
four satellite blocks; empty trailing blocks are left out.

### Computer clock

Every standard sentence with a UTC time field (GGA, RMC, GLL, GNS, ZDA, GBS,
BWC, TLL) sends the PC's current UTC time. RMC also gets the date; ZDA gets
day, month, year and the PC's time zone, using the IEC 61162-1 sign
convention: the value added to local time to obtain UTC (e.g. `05,00` for US
Eastern Standard Time, `08,00` for Pacific, `-05,30` for India). Untick **Use computer clock** on the
Fields tab to send the typed values instead. Custom sentences are sent
exactly as written.

### Map tab and ship simulator

The **🗺 Map** tab shows North America (Canada, the US, Mexico, Central
America and the Caribbean) with coastlines, lakes, major rivers and borders.
The map is part of the program: nothing is downloaded. Smaller rivers
appear as you zoom in.

| Action | How |
|---|---|
| Add a waypoint | Click the map (waypoints are added to the end of the route) |
| Move a waypoint | Drag it, or edit its latitude/longitude in the Waypoints list |
| Delete / insert | Right-click a waypoint, or use **− Delete selected** / **Clear all** |
| Pan / zoom | Drag the map / scroll wheel; **Whole map** and **Center on ship** buttons |

Ship controls:

- **▶ Start / ⏸ Pause / ⟲ Reset** (above the Ship and AIS tabs): run the
  own ship and all AIS contacts on one clock. The ship starts on waypoint 1
  and sails the route; Reset returns it to waypoint 1 and AIS contacts to
  their start positions. Start also works with AIS contacts but no route.
- **Speed** (knots): the ship accelerates or slows to it smoothly.
- **Water depth** (metres, with feet and fathoms shown): one global value,
  changed with the spin box or the **−1 / +1** buttons and applied immediately.
- **End of route**: **Reverse** (default) sails back along the route; Loop
  returns to waypoint 1; Stop halts at the last waypoint.
- **Max rate of turn**: turns are realistic. The ship turns at up to this
  rate, starts each turn before the waypoint (wheel-over), and settles
  back onto the next leg. Large ships: 20-40 °/min, small craft: 120+ °/min.

Heading and position are calculated from the route: legs are rhumb lines
(constant bearing), drawn as straight lines on the map, and course over
ground equals heading (no current or leeway).

**📡 Send ship data…** turns on GGA, RMC, VTG, HDT, ROT, DPT and ZDA at 1 Hz,
routed to every configured output, with position, heading, speed and depth
taken from the ship and time from the PC clock. To have any other supported
sentence follow the ship, tick **Driven by ship simulator** on the Fields tab
(GGA, GLL, GNS, RMC, VTG, HDT, VHW, ROT, DPT, DBT, DBS, DBK). The ship's
fields are then greyed out there.

The route, speed, depth, end-of-route choice, turn rate and map view are
saved in the configuration file. The map is drawn from Natural Earth data
(public domain) at continent scale. It is **not for navigation** and is
not detailed enough for harbours.

### AIS contacts

The **AIS** tab beside **Ship** on the Map tab simulates other vessels'
AIS transmissions.

| Action | How |
|---|---|
| Add a contact | Right-click the map → **Add AIS contact here…**, or **+ Add…** (map center) |
| Edit / delete | Right-click (or double-click) the contact, or use the buttons under the list |
| Move | Drag the contact; this sets its start position |
| Random traffic | Set a number and press **Add random**; **Remove random** deletes them |

- **Contact settings:** name, MMSI, call sign, Class A or B, ship type,
  length and beam, destination, and a status:
  - **Under way:** sails from its start position on a constant course and
    speed (rhumb line), drawn as a triangle with a 6-minute course line.
  - **At anchor** (circle) or **Moored** (square): stays put, reports
    0 kn with AIS navigational status 1 or 5.
- **Random traffic:** contacts are placed on water within 20 NM of the own
  ship (or of the map center if there is no route), at least 0.5 NM away.
  About two thirds are under way (Class A 2–22 kn, Class B 2–12 kn), the rest
  moored or anchored, about three quarters Class A. A random contact that
  sails beyond 20 NM is replaced by a new one inside the area, so the count
  stays constant. Contacts you add yourself are never replaced.
- **MMSI numbers** for new contacts start at `999000001`, a block that real
  vessels don't use; you can type any 9-digit MMSI, but each must be unique.
- **Sending:** tick **Send AIS (!AIVDM)** and at least one output (for
  example the 38400-baud COM port your ECDIS uses for AIS). Messages go out
  while the engine runs:

  | Contact | Position report | Static data |
  |---|---|---|
  | Class A under way | Type 1 every 10 s (0–14 kn), 6 s (14–23 kn), 2 s (>23 kn) | Type 5 every 6 min |
  | Class A moored / anchored | Type 1 every 3 min | Type 5 every 6 min |
  | Class B | Type 18 every 30 s (>2 kn) or 3 min | Types 24A + 24B every 6 min |

  A new contact sends its static data and first position within 3 seconds,
  so the ECDIS shows its name straight away. Messages alternate between AIS
  channels A and B. While the simulation is paused, contacts hold position
  and report 0 kn.
- Contacts and AIS settings are saved in the configuration file.

### Encrypted AIS (USCG EAIS)

A contact marked **Encrypted (USCG EAIS)** in its dialog is sent **only** as
USCG Encrypted AIS (DAC 366). It sends no plain AIS, the way a transponder
in *Restricted* mode behaves. Other contacts stay plain on the same output.
**Encrypted %** under *Random traffic* makes that share of new random
contacts encrypted. Encrypted contacts are drawn in blue with **[E]** and
marked 🔒 in the contact list.

The format is the *EAIS Interface Design Description* **v1.0 (4 June 2014)**
"Blue Force Tracking" (BFT) format in AIS messages 6/8. Set the ECDIS's
STEDS **message selection to 6/8**. In the `$PUCG,STEDS` sentence that is
the third field, `1` ("use VDL messages 6/8 for encrypted transmissions").
An ECDIS set to 25/26 reads other formats and won't show these contacts.

| | Position report | Static data report |
|---|---|---|
| FID | **56** | **57** |
| Fields | the message 1 fields without message ID and repeat indicator: nav status, ROT, SOG, accuracy, position, COG, heading, time stamp, RAIM, comm state | the message 5 fields without message ID and repeat indicator: AIS version, IMO, call sign, name, ship type, dimensions, EPFD, ETA, draught, destination, DTE |
| AIS message | 8, 312 bits, one `!AIVDM` sentence | 8, 568 bits, two `!AIVDM` sentences |
| Sent | every 15 s, or every 30 s once below 3 kn for 3 minutes | every 6 minutes, and at once when you press OK on the contact |

```
type 8 | repeat | MMSI | spare 2                                 (40 bits, clear)
DAC 366 | FID 56/57                                             (16 bits, clear)
fields | XOR checksum 8 | stuffed bits, AES-128-ECB              (256 / 512 bits)
```

- **Cipher:** AES-128. The IDD has no IV field and names no mode, so ECB is
  used (the later IDD v5.4 states ECB). The stuffing fills whole 128-bit
  blocks, so no cipher padding is added.
- **Checksum:** XOR of every byte from the DAC to the last field. A final
  partial byte is right-aligned (IDD §5.4.4).
- Static data comes from the contact: name, call sign, IMO number, ship type,
  length and beam, and destination.

**✉ Text…** on the AIS tab sends an **encrypted text message** (FID 55)
once, from an encrypted contact using its key. It goes to the AIS outputs
while transmitting. Broadcast uses message 8; addressed to an MMSI uses
message 6. Text is upper-case AIS 6-bit characters, up to 137 characters;
long messages go out as multi-part `!AIVDM` sentences.

```
broadcast: type 8 | repeat | MMSI | spare 2
addressed: type 6 | repeat | MMSI | seq 2 | dest. MMSI 30 | retransmit 1 | spare 1
           DAC 366 | FID 55                                          (clear)
           source MMSI 30 | ACK 1 | segment 11 | length 8 | text 6n |
           XOR checksum 8 | stuffed bits                       (AES, 128·k bits)
```

The ACK flag and segment number are "reserved for future use" in v1.0 and
are sent as 0.

**🔑 Keys…** on the AIS tab manages AES-128 keys (32 hex characters, or 16
ASCII characters; *Generate key* makes a random one). Each contact uses its
chosen key or the first enabled key. EAIS traffic carries no key ID: enter
the same key on the ECDIS by hand. New configurations include a test key
(`0123456789ABCDEF0123456789ABCDEF`). **Use test or training keys only,
never operational keys.**

Notes:

- If no enabled, valid key is available, encrypted contacts aren't sent and
  the AIS tab shows a warning. Keys that are 64 hex characters (AES-256)
  are flagged as invalid.
- Requires the `cryptography` package (OpenSSL-backed), included in the
  built program.

#### Emulated EAIS transponder

A real EAIS ECDIS treats its AIS as an *EAIS transponder* and queries it
about once a minute. The generator answers those queries like a configured
transponder, through the connection each query came from. That endpoint
needs **Send** ticked; if it isn't, the Monitor says so once.

| ECDIS sends | Generator replies |
|---|---|
| `$--AIQ,ACA` | `$AIACA`: AIS channels A/B (default 2087/2088), no regional area, in use |
| `$--AIQ,SSD` | `$AISSD`: own-ship call sign, name, antenna position (A/B/C/D) |
| `$--AIQ,VSD` | `$AIVSD`: ship type, draught, persons on board, destination, ETA, nav status |
| `$PUCG,STEDS,Q,…` | `$PUCG,STEDS,R,…`: transmit mode, message selection **1** (6/8), power-up mode, unit type, asset type |
| `$PUCG,STEDS,S,…` | settings stored, then `$PUCG,STEDS,R,…` |
| `$--SSD`, `$--VSD` | own-ship / voyage data stored (no reply) |
| `!--BBM`, `!--ABM` (a message the ECDIS wants transmitted) | `$AIABK` once the last part arrives: type 3 "broadcast completed" for BBM, type 0 "received" for ABM. The message is decoded with the AIS keys and shown in the Monitor (tick **Parsed Fields**) |

The ECDIS builds its own STEDS messages and hands them to the transponder
in BBM/ABM. The user's ECDIS sends text as message 26, DAC 366, **FID 28**
(not a published IDD number), laid out like v5.4 FID 17. It has a CRC-16
inside the encryption (over the plaintext) and another after it (over
DAC … ciphertext), both X.25 with the bytes swapped. The generator doesn't
transmit these messages anywhere; it only acknowledges them.

**📡 Transponder…** on the AIS tab sets these values, or turns the replies
off. Message selection is always reported as 1, because messages 6/8 are the
only EAIS format the generator sends. If the ECDIS asks for 0, the Monitor
notes that it stays 1. Sentence formats: NMEA 0183 4.10 (ACA, SSD, VSD) and
EAIS IDD v1.0 Annex 3 (`$PUCG,STEDS`).

#### Source for the EAIS format

U.S. Coast Guard C3CEN, *Encrypted Automatic Identification System (EAIS)
Interface Design Description (IDD)*, **v1.0, 04 June 2014**. The copy used is
in the
[EPIC USCG FOIA production of 30 Oct 2015](https://archive.epic.org/foia/dhs/uscg/nais/EPIC-15-05-29-USCG-FOIA-20151030-Production-2.pdf).
Page numbers are the IDD's own.

| What | Where in the IDD v1.0 | Code |
|---|---|---|
| Message 8 overhead, DAC/FID in clear | Annex 1 §3.6.1, p.14 | `core/eais.py` (`msg8_bits`) |
| Static data report, FID 57 | Annex 1 §3.6.2.1, pp.15–16 | `core/eais.py` (`static_bits`) |
| Position report, FID 56 | Annex 1 §3.6.2.2, pp.17–19 | `core/eais.py` (`position_bits`) |
| Message 6 overhead (addressed) | Annex 1 §3.4.1, p.10 | `core/eais.py` (`text_bits`) |
| Text message, FID 55 | Annex 1 §3.4.2.2, p.12 | `core/eais.py` (`text_bits`), `ui/dialogs/eais_text_dialog.py` |
| XOR checksum | Annex 1 §5.4.4, p.8 | `core/eais.py` (`xor8`) |
| AES with a 128-bit key | Annex 1 §3.4–3.6 | `core/ais_crypto.py` |
| Restricted-mode rates (15 s / 30 s / 6 min) | Annex 1 §4.3.3, p.6 | `core/ais_sim.py` |
| `$PUCG,STEDS` sentence | Annex 3, p.40 | `core/transponder.py` |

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
    │       ├── Scheduler
    │       │       └── [one background thread]  5ms tick, fires sentences
    │       ├── ShipSimulator + AisTraffic
    │       │       └── stepped by a 10 Hz QTimer on the main thread (one clock)
    │       └── AIS transmit QTimer (5 Hz, main thread)
    │               └── sends due !AIVDM messages to the selected outputs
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
- **The ship publishes immutable snapshots.** `ShipSimulator.step()` runs on
  the main thread and replaces `simulator.state` with a new frozen
  `ShipState`; the scheduler thread only reads that reference when building
  ship-driven sentences, so it never sees a half-updated position.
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
    → build_fn() → NmeaEngine.build_raw(): fills ship fields (ship_sim,
      if "Driven by ship simulator"), then clock fields (nmea_time),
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

The `ship_sim` section holds the Map tab route (waypoints), speed, depth,
end-of-route action, turn rate and map view. The `ais` section holds the AIS
contacts (start position, course, speed, status, identity), the output
selection and the random-traffic settings.

`%USERPROFILE%\.nmea_tool\app_state.json` remembers the last-used file, the
recent-files list and the close-to-tray preference.

To reset to defaults, delete those two files or use:
`Ctrl+Shift+B` → **🗑 Clear Config File**

---

## Rebuilding the Map

`resources/map/north_america.bin` is committed, so normal builds don't need
this. To regenerate it (for example with a different area or detail), download
the Natural Earth GeoJSON layers listed at the top of
`tools/build_map_data.py`, then run:

```bat
python tools/build_map_data.py <folder-with-geojson>
```

Natural Earth (naturalearthdata.com) is public domain; no attribution is
required, but it's credited in the app.

---

## Dependencies

| Package | Version | Purpose | End-user install? |
|---|---|---|---|
| PySide6 | ≥6.6 | Qt UI framework | ❌ Bundled by PyInstaller |
| pyserial | ≥3.5 | COM port access | ❌ Bundled by PyInstaller |
| cryptography | ≥42.0 | Encrypted AIS (AES via OpenSSL) | ❌ Bundled by PyInstaller |
| PyInstaller | ≥6.0 | Build EXE | Developer only |
| pytest | ≥8.0 | Testing | Developer only |

Standard library used for UDP (`socket`), threading (`threading`),
config (`json`), and scheduling (`time`) — zero additional installs.

---

## License

MIT — see [LICENSE](LICENSE).
