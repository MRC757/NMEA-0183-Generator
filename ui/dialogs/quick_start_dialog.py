"""
ui/dialogs/quick_start_dialog.py
Quick Start Guide — displayed from Help menu.
"""

from PySide6.QtWidgets import QDialog, QVBoxLayout, QDialogButtonBox, QTextBrowser
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont


QUICK_START_HTML = """
<html>
<body style="font-family: Segoe UI, Arial, sans-serif; font-size: 10pt; margin: 8px;">

<h2 style="color:#0078d4;">NMEA Tool — Quick Start Guide</h2>

<h3>Overview</h3>
<p>
NMEA Tool generates and transmits NMEA 0183 sentences over COM ports (USB-to-serial
adapters) and UDP network endpoints (Perle Serial Servers, or another program on this
PC such as an ECDIS). It can simulate a ship sailing a route on a built-in map,
simulate AIS traffic, and receive and monitor incoming NMEA.
</p>
<p><b>Contents:</b>
<a href="#conn">1&nbsp;Connections</a> ·
<a href="#ecdis">ECDIS on this PC</a> ·
<a href="#sent">2&nbsp;Sentences</a> ·
<a href="#route">3&nbsp;Routing</a> ·
<a href="#fields">4&nbsp;Fields</a> ·
<a href="#map">5&nbsp;Map &amp; ship</a> ·
<a href="#ais">6&nbsp;AIS</a> ·
<a href="#start">7&nbsp;Start</a> ·
<a href="#monitor">8&nbsp;Monitor</a> ·
<a href="#files">Configuration files</a> ·
<a href="#loop">Loopback test</a>
</p>

<hr/>

<h3><a name="conn"></a>Step 1 — Add a Connection</h3>
<p>Go to the <b>Connections</b> tab.</p>

<p><b>UDP endpoint (Perle / network device):</b></p>
<ol>
  <li>Click <b>+ Add UDP Endpoint</b>.</li>
  <li>Set <b>Host / IP</b> to the device IP address (e.g. <tt>192.168.1.100</tt>).</li>
  <li>Set <b>Remote Port</b> to the device's UDP port (NMEA default is <tt>10110</tt>).</li>
  <li>For Perle devices, set <b>Local Port</b> to the same value. This locks the
      outgoing source port so the device routes return traffic correctly after a
      restart. Otherwise leave it on <tt>auto</tt>.</li>
  <li>New endpoints only <b>Send</b>. To also receive, tick <b>Receive</b>; it listens
      on the <b>Listen Port</b> (<tt>same</tt> = the Remote Port).</li>
  <li>Check <b>Enabled</b>.</li>
</ol>

<p><b>COM port (USB-to-serial adapter):</b></p>
<ol>
  <li>Click <b>+ Add COM Port</b>, then <b>↻ Refresh Ports</b> to populate the list.</li>
  <li>Select the port, baud rate (NMEA standard is <tt>4800</tt>; AIS is usually
      <tt>38400</tt>), and parity. <b>🔍 Detect Baud Rate</b> can find the rate of a
      device that is sending (the port must not be open in the engine).</li>
  <li>Check <b>Enabled</b>.</li>
</ol>

<p>To remove a row, click its row number or any field in it, then <b>− Remove
Selected</b>. Changes are shown as <i>not applied</i> until you click <b>Apply
Changes</b>, which restarts the engine and opens the connections. An invalid
<b>Host / IP</b> (e.g. <tt>192.168..61</tt>) turns red, and Apply Changes won't
apply until it's fixed.</p>

<h3><a name="ecdis"></a>Sending to an ECDIS on this PC</h3>
<ol>
  <li>In the ECDIS, set an NMEA input to <b>UDP</b> on a port (e.g. <tt>10110</tt>),
      listening on <tt>127.0.0.1</tt> or all addresses, and start it. Use a second
      port (e.g. <tt>10111</tt>) if it takes AIS separately.</li>
  <li>Click <b>🖥 Same-PC ECDIS…</b> on the Connections tab and enter the port(s).
      Each shows <b>✓ ECDIS appears to be listening</b> once the ECDIS has it open.</li>
  <li>Click <b>Set up</b>. This creates send-only endpoints to <tt>127.0.0.1</tt>,
      routes all sentences to the NMEA port and AIS to the AIS port, and applies.</li>
</ol>
<p>For endpoints on this PC, <b>Receive</b> stays off unless you set a Listen Port
different from the Remote Port, so this program never takes the ECDIS's port.</p>

<hr/>

<h3><a name="sent"></a>Step 2 — Add Sentences</h3>
<p>Go to the <b>Sentences</b> tab.</p>
<ol>
  <li>Browse or search the <b>Sentence Library</b> on the left.</li>
  <li>Click a sentence type to select it, then click <b>+ Add to Active</b>.</li>
  <li>Set the <b>Rate (Hz)</b> — e.g. <tt>1.0</tt> for once per second.</li>
  <li>To add a proprietary or custom sentence, click <b>+ Add Custom Sentence</b>
      and use the visual editor. You can paste a captured sentence into the
      Import box to reverse-engineer its fields automatically.</li>
</ol>
<p>Tip: <b>Map → 📡 Send ship data…</b> adds GGA, RMC, VTG, HDT, ROT, DPT and ZDA in
one click, driven by the simulated ship (step 5).</p>

<hr/>

<h3><a name="route"></a>Step 3 — Route Sentences to Outputs</h3>
<p>
Select a sentence in the <b>Active Sentences</b> table.
The <b>Output Routing</b> panel at the bottom lists all configured connections.
Click one or more to assign that sentence to those outputs.
Each sentence can be routed to a different set of outputs independently.
</p>

<hr/>

<h3><a name="fields"></a>Step 4 — Edit Field Values</h3>
<p>Go to the <b>Fields</b> tab.</p>
<p>
Select a sentence on the left. The table on the right shows every field with
its description, units, and current value. Edit the <b>Value</b> column directly.
Fields with a fixed set of valid values show a drop-down. A live sentence
preview updates at the bottom of the panel.
</p>
<ul>
  <li><b>Use computer clock (UTC)</b> — time and date fields (GGA, RMC, GLL, ZDA…)
      come from this PC's clock. Untick to send the typed values.</li>
  <li><b>Driven by ship simulator</b> — position, heading, speed and depth come from
      the ship on the Map tab.</li>
  <li><b>Simulated satellites</b> (GSA, GSV) — satellites consistent with GGA's
      <i>Number of Satellites</i> and <i>HDOP</i>; GSV is sent as several sentences
      when more than 4 satellites are in view.</li>
</ul>
<p>Fields set by the clock or the simulator are shown greyed out.</p>

<hr/>

<h3><a name="map"></a>Step 5 — Map and Ship Simulator</h3>
<p>Go to the <b>🗺 Map</b> tab (North America with major rivers, built in).</p>
<ol>
  <li><b>Click the map</b> to add waypoints. Drag a waypoint to move it; right-click
      to delete or insert one. Scroll to zoom, drag to pan.</li>
  <li>On the <b>Ship</b> panel set <b>Speed</b>, <b>Water depth</b> (one global value;
      use the spin box or <b>−1 / +1</b>), <b>End of route</b> (Reverse, Loop or Stop)
      and <b>Max rate of turn</b>.</li>
  <li>Click <b>📡 Send ship data…</b> to enable the ship's sentences.</li>
  <li>Click <b>▶ Start</b>. The ship sails the route with realistic turns;
      <b>⏸ Pause</b> freezes it and <b>⟲ Reset</b> returns it to waypoint 1.</li>
</ol>

<hr/>

<h3><a name="ais"></a>Step 6 — AIS Contacts</h3>
<p>Open the <b>AIS</b> panel beside <b>Ship</b> on the Map tab.</p>
<ul>
  <li><b>Right-click the map → Add AIS contact here…</b> to add a contact: name, MMSI,
      Class A or B, ship type, size, and <b>Under way</b> (course and speed),
      <b>At anchor</b> or <b>Moored</b>.</li>
  <li>Drag a contact to move its start position; right-click it to edit or delete.</li>
  <li><b>Add random</b> places the chosen number of contacts on water within 20 NM of
      the ship; one that leaves the area is replaced by a new one inside it.</li>
  <li>Tick <b>Send AIS (!AIVDM)</b> and the output(s) to transmit. Contacts report at
      realistic ITU-R M.1371 rates and move with Start / Pause / Reset.</li>
  <li><b>Encrypted contacts (USCG EAIS):</b> tick <b>Encrypted</b> in the contact
      dialog (or set <b>Encrypted %</b> for random traffic) and pick its asset type and
      operational status. The contact is then sent <i>only</i> as USCG Encrypted AIS
      (DAC 366, AES-128-ECB, CRC-16): a situation report every 15 s (30 s when slower
      than 3 kn for 3 minutes) and static data every 6 minutes. <b>EAIS format</b> on
      the AIS tab picks <i>v5.4 (2017)</i>, message 26 with FID 38/39, or
      <i>v5 (2016)</i>, message 25 with FID 11/12; use the one your ECDIS
      implements. Encrypted contacts are shown in blue with <b>[E]</b>. Manage keys with
      <b>🔑 Keys…</b> (32 hex characters); enter the same key on the ECDIS. Use test
      or training keys only, never operational keys.</li>
</ul>

<hr/>

<h3><a name="start"></a>Step 7 — Start the Engine</h3>
<p>
Click <b>Engine → Start</b> (or use the tray icon menu).
The engine starts automatically on launch if any connection is enabled, and
<b>Apply Changes</b> restarts it.
</p>

<hr/>

<h3><a name="monitor"></a>Step 8 — Monitor Traffic</h3>
<p>Go to the <b>Monitor</b> tab.</p>
<ul>
  <li><span style="color:#4fc3f7;"><b>Blue</b></span> — sentences transmitted (TX)</li>
  <li><span style="color:#a5d6a7;"><b>Green</b></span> — sentences received (RX)</li>
  <li><span style="color:#fff176;"><b>Yellow</b></span> — parsed field values</li>
  <li><span style="color:#ef9a9a;"><b>Red</b></span> — errors and warnings</li>
</ul>
<p>
Use the <b>Filter</b> box to show only lines containing a keyword
(e.g. <tt>GGA</tt>, <tt>AIVDM</tt>, <tt>COM3</tt>, <tt>error</tt>).
Click <b>⏸ Pause</b> to freeze the display (up to 2000 lines are held),
then <b>▶ Resume</b> to show them. <b>Max lines</b> sets how much history is kept.
Click <b>💾 Save Log</b> to write the current log to a text file.
</p>

<hr/>

<h3><a name="files"></a>Configuration Files</h3>
<ul>
  <li><b>File → Save Configuration</b> (<b>Ctrl+S</b>) saves everything — connections,
      sentences, fields, routes, the map route, ship settings and AIS contacts — to the
      file named in the window title.</li>
  <li><b>Save Configuration As…</b> (<b>Ctrl+Shift+S</b>) keeps different setups
      anywhere; <b>Open Configuration…</b> (<b>Ctrl+O</b>) and <b>Open Recent</b> switch
      between them. The last-used file opens at startup.</li>
  <li>Quitting with unsaved changes asks whether to <b>Save</b>, <b>Discard</b> or
      <b>Cancel</b>; without changes the file isn't touched.</li>
  <li><b>View → Minimize to Tray on Close</b> chooses whether the window's close button
      keeps the program running in the tray or quits it.</li>
</ul>

<hr/>

<h3><a name="loop"></a>Loopback Test (no hardware needed)</h3>
<p>Check that sending and receiving work, using two endpoints on this PC:</p>
<ol>
  <li><b>Endpoint A (sender):</b> Host <tt>127.0.0.1</tt>, Remote Port <tt>10120</tt>,
      Local Port <tt>auto</tt>, Send ✓, Receive ✗, Enabled ✓.</li>
  <li><b>Endpoint B (receiver):</b> Host <tt>127.0.0.1</tt>, Remote Port <tt>10121</tt>,
      Send ✗, Receive ✓, <b>Listen Port <tt>10120</tt></b>, Enabled ✓.</li>
  <li>Click <b>Apply Changes</b>.</li>
  <li>Add a sentence (e.g. GGA) and route it to endpoint A only.</li>
  <li>Start the engine — the Monitor shows each sentence as TX on
      <tt>UDP:127.0.0.1:10120</tt> and RX on <tt>UDP:127.0.0.1:10121</tt>.</li>
</ol>
<p>Use ports that no other program (such as an ECDIS) is using.</p>

</body>
</html>
"""


class QuickStartDialog(QDialog):

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Quick Start Guide")
        self.setMinimumSize(640, 600)
        self.resize(760, 720)
        self.setModal(False)  # Non-modal so user can follow along in the main window

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)

        browser = QTextBrowser()
        browser.setOpenExternalLinks(True)
        browser.setHtml(QUICK_START_HTML)
        layout.addWidget(browser)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.close)
        layout.addWidget(buttons)
