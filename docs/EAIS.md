# Encrypted AIS (USCG EAIS)

*Part of the [NMEA Tool](../README.md). How the generator sends USCG Encrypted
AIS and emulates an EAIS transponder.*

**Contents:** [ECDIS setup](#ecdis-setup) · [Message layouts (bit level)](#message-layouts-bit-level) · [Keys](#keys) · [Emulated EAIS transponder](#emulated-eais-transponder) · [Source for the EAIS format](#source-for-the-eais-format)

A contact marked **Encrypted (USCG EAIS)** in its dialog is sent **only** as
USCG Encrypted AIS (DAC 366), with no plain AIS, the way a transponder in
*Restricted* mode behaves. Other contacts stay plain on the same output.
**Encrypted %** under *Random traffic* makes that share of new random
contacts encrypted. Encrypted contacts are drawn in blue with **[E]** and
marked 🔒 in the contact list.

The format is the *EAIS Interface Design Description* **v1.0 (4 June 2014)**
"Blue Force Tracking" (BFT) format in AIS messages 6/8. It is the format the
USCG ECDIS displays.

| What | AIS message | FID | Sent |
|---|---|---|---|
| Position report (track) | 8, 312 bits, 1 sentence | **56** | every 15 s; every 30 s once below 3 kn for 3 minutes |
| Static data report | 8, 568 bits, 2 sentences | **57** | every 6 minutes, and at once when you press OK on the contact |
| Text, broadcast | 8, 184–952 bits | **55** | once, from ✉ Text… |
| Text, addressed | 6, 216–984 bits | **55** | once, from ✉ Text… |

## ECDIS setup

1. **Network:** the ECDIS is a UDP endpoint like any other device; on the
   same PC, use the Windows Loopback Adapter. Add an endpoint with its
   address and the port it reads AIS on. Tick **Send** (contacts, text,
   transponder replies) and **Receive** (its queries and messages). If it
   sends back to a different port, set that as the **Listen Port**. The
   USCG ECDIS's AIS port is "in/out 6142/6102".
2. **AIS output:** Map → AIS → tick **Send AIS** and that endpoint.
3. **Key:** the same AES-128 key on both (🔑 Keys… here; the ECDIS's EAIS
   key setting there). Messages carry no key ID.
4. **STEDS message selection = 6/8:** in the ECDIS's EAIS / BFT settings.
   In its `$PUCG,STEDS` sentence that is the third field = `1`, e.g.
   `$PUCG,STEDS,Q,0,1,0,0,0000`.
5. Mark contacts **Encrypted**. Their static data shows after the first
   FID 57 report (up to 6 minutes, or press OK on the contact).

## Message layouts (bit level)

All three FIDs share the same frame. Everything after the FID is encrypted
with AES-128 in ECB mode. The IDD has no IV field and names no mode (the
later IDD v5.4 states ECB). An 8-bit XOR checksum and zero stuffing fill
whole 128-bit blocks, so no cipher padding is added.

```
message 8 (broadcast)   type 8 | repeat 2 | source MMSI 30 | spare 2            40 bits, clear
message 6 (addressed)   type 6 | repeat 2 | source MMSI 30 | sequence 2 |
                        destination MMSI 30 | retransmit 1 | spare 1            72 bits, clear
binary data             DAC 366 (10) | FID (6)                                  16 bits, clear
                        fields | XOR checksum 8 | zero stuffing                 AES-128-ECB, 128·k bits
```

**XOR checksum (IDD §5.4.4):** XOR of every byte from the DAC to the last
field, before encryption. If the bits don't fill a whole number of bytes,
the remainder is right-aligned in a byte (high bits zero) and XOR-ed too.
FID 56 (176 bits) and FID 57 (432 bits) are whole bytes; FID 55 is
66 + 6n bits.

**FID 56 Position Report**: the message 1 fields without message ID and
repeat indicator. Plaintext offsets, 256 bits:

| Bits | Field | Width | Generator sends |
|---|---|---|---|
| 0 | User ID (MMSI) | 30 | contact MMSI |
| 30 | Navigational status | 4 | 0 under way, 1 at anchor, 5 moored |
| 34 | Rate of turn | 8 | 0 under way, −128 (n/a) otherwise |
| 42 | SOG, 0.1 kn | 10 | contact speed (0 while paused, moored or anchored) |
| 52 | Position accuracy | 1 | 0 |
| 53 | Longitude, 1/10 000 min | 28 | signed, east positive |
| 81 | Latitude, 1/10 000 min | 27 | signed, north positive |
| 108 | COG, 0.1° | 12 | contact course |
| 120 | True heading | 9 | = course |
| 129 | Time stamp (UTC second) | 6 | current second |
| 135 | Special manoeuvre | 2 | 0 |
| 137 | Spare | 3 | 0 |
| 140 | RAIM | 1 | 0 |
| 141 | Communication state | 19 | 0 |
| 160 | XOR checksum | 8 | |
| 168 | Stuffing | 88 | zeros |

**FID 57 Static Data Report**: the message 5 fields without message ID
and repeat indicator. Plaintext offsets, 512 bits:

| Bits | Field | Width | Generator sends |
|---|---|---|---|
| 0 | User ID (MMSI) | 30 | contact MMSI |
| 30 | AIS version | 2 | 0 |
| 32 | IMO number | 30 | contact IMO (0 = not available) |
| 62 | Call sign, 7 × 6-bit | 42 | contact call sign |
| 104 | Name, 20 × 6-bit | 120 | contact name |
| 224 | Ship type | 8 | contact ship type |
| 232 | Dimensions A/B/C/D (m) | 9/9/6/6 | from length and beam |
| 262 | EPFD type | 4 | 1 (GPS) |
| 266 | ETA month/day/hour/minute | 4/5/5/6 | 0/0/24/60 (not available) |
| 286 | Draught, 0.1 m | 8 | length / 20, at least 1.0 m |
| 294 | Destination, 20 × 6-bit | 120 | contact destination |
| 414 | DTE | 1 | 0 |
| 415 | Spare | 1 | 0 |
| 416 | XOR checksum | 8 | |
| 424 | Stuffing | 88 | zeros |

**FID 55 Text Message**. Plaintext offsets, 128·k bits:

| Bits | Field | Width | Generator sends |
|---|---|---|---|
| 0 | Source MMSI | 30 | sending contact |
| 30 | Acknowledgement flag | 1 | 0 ("reserved for future use" in v1.0) |
| 31 | Segment number | 11 | 0 (reserved) |
| 42 | Text length (characters) | 8 | n, 0–137 |
| 50 | Text, n × 6-bit | 6n | upper-case AIS characters |
| 50 + 6n | XOR checksum | 8 | |
| 58 + 6n | Stuffing | to 128·k | zeros; k = 1 for 0–11 characters, 2 for 12–33, 3 for 34–54, 4 for 55–75, 5 for 76–97, 6 for 98–118, 7 for 119–137 |

## Keys

**🔑 Keys…** on the AIS tab manages AES-128 keys (32 hex characters, or 16
ASCII characters; *Generate key* makes a random one). Each contact uses its
chosen key or the first enabled key. If no enabled, valid key is available,
encrypted contacts aren't sent and the AIS tab shows a warning. Keys that are
64 hex characters (AES-256) are flagged as invalid. **Use test or training
keys only, never operational keys.** Encryption needs the `cryptography`
package (OpenSSL-backed), included in the built program.

## Emulated EAIS transponder

An EAIS ECDIS treats its AIS as an *EAIS transponder*, queries it about once
a minute, and hands it messages to transmit. The generator answers like a
configured transponder, through the connection each sentence came from.
That endpoint needs **Send** ticked; if it isn't, the Monitor says so once.

| ECDIS sends | Generator replies |
|---|---|
| `$--AIQ,ACA` | `$AIACA`: AIS channels A/B (default 2087/2088), no regional area, in use |
| `$--AIQ,SSD` | `$AISSD`: own-ship call sign, name, antenna position (A/B/C/D) |
| `$--AIQ,VSD` | `$AIVSD`: ship type, draught, persons on board, destination, ETA, nav status |
| `$PUCG,STEDS,Q,…` | `$PUCG,STEDS,R,…`: transmit mode, message selection **1** (6/8), power-up mode, unit type, asset type |
| `$PUCG,STEDS,S,…` | settings stored, then `$PUCG,STEDS,R,…` |
| `$--SSD`, `$--VSD` | own-ship / voyage data stored (no reply) |
| `!--BBM`, `!--ABM` (a message the ECDIS wants transmitted) | `$AIABK` once the last part arrives: type 3 "broadcast completed" for BBM, type 0 "received" for ABM. The message is decoded with the AIS keys and shown in the Monitor (tick **Parsed Fields**) |

**📡 Transponder…** on the AIS tab sets these values, or turns the replies
off. Message selection is always reported as 1, because messages 6/8 are the
only EAIS format the generator sends. If the ECDIS asks for 0, the Monitor
notes that it stays 1. Sentence formats: NMEA 0183 4.10 (ACA, SSD, VSD, ABK)
and EAIS IDD v1.0 Annex 3 (`$PUCG,STEDS`).

**Own-ship reports.** Like a real transponder, the generator also sends
`!AIVDO` to the AIS outputs: message 1 (own position) every second and
message 5 (static and voyage data) every 6 minutes and whenever those
settings change. The position comes from the ship simulation, or else from
the position typed into GGA, RMC or GLL. MMSI and IMO are set in
**📡 Transponder…**. The ECDIS fills its AIS **Own Ship** page from these;
without them every field there shows *Missing*.

The ECDIS's queries:

```
$ECAIQ,ACA*30
$ECAIQ,SSD*37
$ECAIQ,VSD*32
$PUCG,STEDS,Q,0,1,0,0,0000*28
```

**Text sent by the ECDIS.** The ECDIS builds its own STEDS messages and
passes them in `!ECBBM` / `!ECABM` as the binary part of the AIS message (no
header). A text from the ECDIS looks like:

```
!ECBBM,1,1,1,1,26,<27 characters>,2*hh     total 1, part 1, sequence 1, channel A, message 26
```

That is AIS message **26** (structured), DAC 366, **FID 28**, even with the
ECDIS set to 6/8. FID 28 matches no published IDD's text message; v5.4 uses
FID 17. The layout is the v5.4 FID 17 one, with a second CRC:

| Part | Bits | Notes |
|---|---|---|
| DAC 366, FID 28 | 16 | clear |
| version 3 · linkage ID 10 · ACK flag 1 · text length 8 · text 6n · zero padding · **CRC-16** | 128·k | AES-128-ECB. The CRC covers the plaintext before it |
| **CRC-16** | 16 | over DAC … ciphertext, after encryption |

Both CRCs are the RFC 1662 FCS-16 (CRC-16/X.25: polynomial 0x1021
reflected, initial value and final XOR 0xFFFF) with the two bytes swapped.
The generator only acknowledges these messages; it doesn't transmit them.
`core/transponder.py` (`decode_binary`) decodes them.

## Source for the EAIS format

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
| Messages 6/8 vs 25/26 (*either* annex, not both) | Annex 3 §1.5, p.39 | — |
