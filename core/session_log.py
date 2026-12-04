"""
core/session_log.py
Records everything the generator sends and receives (plus errors and parsed
fields) to a text file with UTC timestamps, for reviewing a session later.
Unlike the Monitor, it ignores the display filters and keeps every line.

Each recording is a new file, NMEA_Log_<local date>_<local time>.txt, in the
chosen folder; past MAX_FILE_BYTES it continues in a new file. Lines look like

    2026-12-04T19:55:01.123Z  TX     UDP:192.168.0.61:6142  !AIVDM,1,1,,B,...
"""

from __future__ import annotations

import os
import threading
from datetime import datetime, timezone
from typing import Optional

MAX_FILE_BYTES = 100 * 1024 * 1024        # start a new file past 100 MB
KINDS = ("TX", "RX", "PARSED", "ERROR")


class SessionLog:

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._file = None
        self._folder = ""
        self.path = ""
        self.lines = 0
        self.error = ""                    # why recording stopped ('' = it didn't fail)

    @property
    def active(self) -> bool:
        return self._file is not None

    def start(self, folder: str) -> str:
        """Start recording into a new file in `folder`. Returns '' or an error."""
        self.stop()
        self._folder = folder
        self.error = ""
        return self._open()

    def _open(self) -> str:
        try:
            os.makedirs(self._folder, exist_ok=True)
            now = datetime.now()
            name = now.strftime("NMEA_Log_%Y%m%d_%H%M%S")
            path = os.path.join(self._folder, name + ".txt")
            n = 1
            while os.path.exists(path):     # two files in the same second
                n += 1
                path = os.path.join(self._folder, f"{name}_{n}.txt")
            f = open(path, "w", encoding="utf-8", newline="\n")
            utc = datetime.now(timezone.utc)
            f.write(f"# NMEA Tool session log, started {now:%Y-%m-%d %H:%M:%S} local, "
                    f"{utc:%Y-%m-%d %H:%M:%S} UTC\n"
                    "# UTC time  direction  connection  sentence\n")
        except OSError as e:
            return f"Can't record to {self._folder}: {e}"
        with self._lock:
            self._file, self.path = f, path
        return ""

    def write(self, kind: str, source: str, text: str) -> None:
        with self._lock:
            f = self._file
            if f is None:
                return
            stamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
            line = f"{stamp[:23]}Z  {kind:<6} {source}  {text.rstrip()}\n"
            try:
                f.write(line)
                self.lines += 1
                roll = f.tell() > MAX_FILE_BYTES
            except (OSError, ValueError) as e:
                self.error = f"Recording stopped: {e}"
                self._close_locked()
                return
        if roll:
            with self._lock:
                self._close_locked()
            err = self._open()
            if err:
                self.error = err

    def flush(self) -> None:
        with self._lock:
            if self._file is not None:
                try:
                    self._file.flush()
                except OSError as e:
                    self.error = f"Recording stopped: {e}"
                    self._close_locked()

    def stop(self) -> None:
        with self._lock:
            self._close_locked()

    def _close_locked(self) -> None:
        f, self._file = self._file, None
        if f is not None:
            try:
                f.close()
            except OSError:
                pass

    def size_bytes(self) -> Optional[int]:
        try:
            return os.path.getsize(self.path) if self.path else None
        except OSError:
            return None
