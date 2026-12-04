"""
ui/tabs/monitor_tab.py
Monitor tab: live scrolling NMEA sentence display with selectable filters.
"""

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QPlainTextEdit,
    QPushButton, QCheckBox, QLabel, QSpinBox, QFrame,
    QLineEdit
)
from PySide6.QtGui import QTextCharFormat, QColor, QFont, QTextCursor
from PySide6.QtCore import Qt, QDateTime, QTimer
from collections import deque
import os

from config.app_config import AppConfig


# Lines are collected and written to the log in batches, so heavy traffic
# (many AIS contacts plus navigation sentences) doesn't repaint per line.
FLUSH_INTERVAL_MS = 150

# Colour scheme for each message type
COLOURS = {
    "sent":     "#4fc3f7",   # Light blue
    "received": "#a5d6a7",   # Light green
    "parsed":   "#fff176",   # Yellow
    "error":    "#ef9a9a",   # Light red
}


class MonitorTab(QWidget):

    def __init__(self, config: AppConfig, engine, parent=None):
        super().__init__(parent)
        self._config = config
        self._engine = engine
        self._paused = False
        self._pending: deque = deque(maxlen=2000)     # held while paused
        self._batch: deque = deque(maxlen=self._config.monitor.max_lines)
        self._stats_dirty = False
        self._setup_ui()
        self._flush_timer = QTimer(self)
        self._flush_timer.setInterval(FLUSH_INTERVAL_MS)
        self._flush_timer.timeout.connect(self._flush)
        self._flush_timer.start()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)

        # ---- Filter bar ----
        filter_row = QHBoxLayout()

        self._cb_sent = QCheckBox("Sent")
        self._cb_sent.setChecked(self._config.monitor.show_sent)
        self._cb_sent.setStyleSheet(f"color: {COLOURS['sent']};")
        filter_row.addWidget(self._cb_sent)

        self._cb_received = QCheckBox("Received")
        self._cb_received.setChecked(self._config.monitor.show_received)
        self._cb_received.setStyleSheet(f"color: {COLOURS['received']};")
        filter_row.addWidget(self._cb_received)

        self._cb_parsed = QCheckBox("Parsed Fields")
        self._cb_parsed.setChecked(self._config.monitor.show_parsed)
        self._cb_parsed.setStyleSheet(f"color: {COLOURS['parsed']};")
        filter_row.addWidget(self._cb_parsed)

        self._cb_errors = QCheckBox("Errors")
        self._cb_errors.setChecked(self._config.monitor.show_errors)
        self._cb_errors.setStyleSheet(f"color: {COLOURS['error']};")
        filter_row.addWidget(self._cb_errors)

        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.VLine)
        filter_row.addWidget(sep)

        filter_row.addWidget(QLabel("Filter:"))
        self._filter_edit = QLineEdit()
        self._filter_edit.setPlaceholderText("e.g. GGA, COM3, error...")
        self._filter_edit.setMinimumWidth(160)
        filter_row.addWidget(self._filter_edit)

        filter_row.addStretch()

        filter_row.addWidget(QLabel("Max lines:"))
        self._max_lines_spin = QSpinBox()
        self._max_lines_spin.setRange(50, 5000)
        self._max_lines_spin.setValue(self._config.monitor.max_lines)
        self._max_lines_spin.setSingleStep(100)
        filter_row.addWidget(self._max_lines_spin)

        sep2 = QFrame()
        sep2.setFrameShape(QFrame.Shape.VLine)
        filter_row.addWidget(sep2)

        self._pause_btn = QPushButton("⏸ Pause")
        self._pause_btn.setCheckable(True)
        self._pause_btn.toggled.connect(self._on_pause_toggled)
        filter_row.addWidget(self._pause_btn)

        self._clear_btn = QPushButton("🗑 Clear")
        self._clear_btn.clicked.connect(self._clear)
        filter_row.addWidget(self._clear_btn)

        self._save_btn = QPushButton("💾 Save Log")
        self._save_btn.clicked.connect(self._save_log)
        filter_row.addWidget(self._save_btn)

        layout.addLayout(filter_row)

        # ---- Record to file ----
        rec_row = QHBoxLayout()
        self._cb_record = QCheckBox("⏺ Record to file")
        self._cb_record.setToolTip(
            "Save everything sent and received (plus errors and parsed fields) "
            "with UTC timestamps to a text file, whatever the filters above show. "
            "Each recording is a new file in the folder. Left on, it starts "
            "again the next time the program opens.")
        rec_row.addWidget(self._cb_record)
        self._rec_folder_btn = QPushButton("📁 Folder…")
        self._rec_folder_btn.setToolTip("Choose where recordings are saved")
        self._rec_folder_btn.clicked.connect(self._choose_record_folder)
        rec_row.addWidget(self._rec_folder_btn)
        self._rec_open_btn = QPushButton("Open Folder")
        self._rec_open_btn.clicked.connect(self._open_record_folder)
        rec_row.addWidget(self._rec_open_btn)
        self._rec_status = QLabel()
        self._rec_status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        rec_row.addWidget(self._rec_status, 1)
        layout.addLayout(rec_row)
        self._cb_record.toggled.connect(self._on_record_toggled)
        self._engine.recording_changed.connect(self._update_record_status)
        self._rec_timer = QTimer(self)
        self._rec_timer.setInterval(1000)
        self._rec_timer.timeout.connect(self._update_record_status)
        self._rec_timer.start()
        if self._config.monitor.record_to_file:
            self._cb_record.setChecked(True)
        else:
            self._update_record_status()

        # Save filter settings back to config when changed
        self._cb_sent.toggled.connect(
            lambda v: setattr(self._config.monitor, "show_sent", v))
        self._cb_received.toggled.connect(
            lambda v: setattr(self._config.monitor, "show_received", v))
        self._cb_parsed.toggled.connect(
            lambda v: setattr(self._config.monitor, "show_parsed", v))
        self._cb_errors.toggled.connect(
            lambda v: setattr(self._config.monitor, "show_errors", v))
        self._max_lines_spin.valueChanged.connect(
            lambda v: setattr(self._config.monitor, "max_lines", v))

        # ---- Log display ----
        self._log = QPlainTextEdit()
        self._log.setReadOnly(True)
        self._log.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        font = QFont("Consolas", 9)
        font.setStyleHint(QFont.StyleHint.TypeWriter)
        self._log.setFont(font)
        self._log.setMaximumBlockCount(self._max_lines_spin.value())
        self._max_lines_spin.valueChanged.connect(self._log.setMaximumBlockCount)
        self._max_lines_spin.valueChanged.connect(self._resize_batch)
        layout.addWidget(self._log)

        # ---- Stats bar ----
        stats_row = QHBoxLayout()
        self._stats_sent = QLabel("Sent: 0")
        self._stats_recv = QLabel("Received: 0")
        self._stats_err = QLabel("Errors: 0")
        stats_row.addWidget(self._stats_sent)
        stats_row.addWidget(QLabel("|"))
        stats_row.addWidget(self._stats_recv)
        stats_row.addWidget(QLabel("|"))
        stats_row.addWidget(self._stats_err)
        stats_row.addStretch()
        layout.addLayout(stats_row)

        self._count_sent = 0
        self._count_recv = 0
        self._count_err = 0

    # -----------------------------------------------------------------------
    # Engine signal handlers (called on main thread via Qt signals)
    # -----------------------------------------------------------------------

    def on_sentence_sent(self, output_id: str, raw: str) -> None:
        if not self._cb_sent.isChecked():
            return
        self._count_sent += 1
        self._stats_dirty = True
        self._append(f"[TX] [{output_id}]  {raw}", "sent")

    def on_sentence_received(self, source_id: str, raw: str) -> None:
        if not self._cb_received.isChecked():
            return
        self._count_recv += 1
        self._stats_dirty = True
        self._append(f"[RX] [{source_id}]  {raw}", "received")

    def on_sentence_parsed(self, source_id: str, sentence_id: str, parsed: dict) -> None:
        if not self._cb_parsed.isChecked():
            return
        fields_str = "  ".join(f"{k}={v}" for k, v in parsed.items() if v)
        self._append(
            f"[PARSED] {sentence_id} from [{source_id}]:  {fields_str}", "parsed"
        )

    def on_error(self, source_id: str, msg: str) -> None:
        if not self._cb_errors.isChecked():
            return
        self._count_err += 1
        self._stats_dirty = True
        self._append(f"[ERROR] [{source_id}]  {msg}", "error")

    # -----------------------------------------------------------------------
    # Internal
    # -----------------------------------------------------------------------

    def _append(self, text: str, msg_type: str) -> None:
        # Apply text filter
        filter_text = self._filter_edit.text().lower().strip()
        if filter_text and filter_text not in text.lower():
            return

        timestamp = QDateTime.currentDateTime().toString("hh:mm:ss.zzz")
        line = f"{timestamp}  {text}"

        if self._paused:
            self._pending.append((line, msg_type))
            return

        self._batch.append((line, msg_type))

    def _resize_batch(self, max_lines: int) -> None:
        self._batch = deque(self._batch, maxlen=max_lines)

    def _flush(self) -> None:
        """Write queued lines in one edit, scroll once, update the counters."""
        if self._stats_dirty:
            self._stats_dirty = False
            self._stats_sent.setText(f"Sent: {self._count_sent}")
            self._stats_recv.setText(f"Received: {self._count_recv}")
            self._stats_err.setText(f"Errors: {self._count_err}")
        if not self._batch:
            return
        lines = list(self._batch)
        self._batch.clear()
        self._write_lines(lines)

    def _write_lines(self, lines) -> None:
        formats = {}
        cursor = self._log.textCursor()
        cursor.beginEditBlock()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        for line, msg_type in lines:
            fmt = formats.get(msg_type)
            if fmt is None:
                fmt = QTextCharFormat()
                fmt.setForeground(QColor(COLOURS.get(msg_type, "#ffffff")))
                formats[msg_type] = fmt
            cursor.insertText(line + "\n", fmt)
        cursor.endEditBlock()

        # Auto-scroll to bottom
        scrollbar = self._log.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    def _on_pause_toggled(self, checked: bool) -> None:
        self._paused = checked
        self._pause_btn.setText("▶ Resume" if checked else "⏸ Pause")

        if not checked:
            # Release the lines held while paused, in order
            self._batch.extend(self._pending)
            self._pending.clear()
            self._flush()

    def _clear(self) -> None:
        self._log.clear()
        self._pending.clear()
        self._batch.clear()
        self._count_sent = 0
        self._count_recv = 0
        self._count_err = 0
        self._stats_sent.setText("Sent: 0")
        self._stats_recv.setText("Received: 0")
        self._stats_err.setText("Errors: 0")

    # ---- Record to file -----------------------------------------------------

    def record_folder(self) -> str:
        folder = self._config.monitor.record_folder
        if not folder:
            from PySide6.QtCore import QStandardPaths
            docs = QStandardPaths.writableLocation(
                QStandardPaths.StandardLocation.DocumentsLocation)
            folder = os.path.join(docs, "NMEA Tool Logs")
        return folder

    def _on_record_toggled(self, on: bool) -> None:
        self._config.monitor.record_to_file = on
        if not on:
            self._engine.stop_recording()
            return
        err = self._engine.start_recording(self.record_folder())
        if err:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(self, "Record to File", err)
            self._cb_record.setChecked(False)

    def _choose_record_folder(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        folder = QFileDialog.getExistingDirectory(
            self, "Folder for Recordings", self.record_folder())
        if not folder:
            return
        self._config.monitor.record_folder = folder
        if self._engine.recorder.active:          # continue in the new folder
            self._on_record_toggled(True)
        self._update_record_status()

    def _open_record_folder(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        folder = self.record_folder()
        os.makedirs(folder, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

    def _update_record_status(self) -> None:
        rec = self._engine.recorder
        if rec.active:
            size = rec.size_bytes() or 0
            self._rec_status.setText(
                f"Recording to {rec.path}  ({size / 1048576:.1f} MB, {rec.lines:,} lines)")
            self._rec_status.setStyleSheet(f"color: {COLOURS['error']};")
        else:
            if self._cb_record.isChecked():          # stopped by a write error
                self._cb_record.blockSignals(True)
                self._cb_record.setChecked(False)
                self._cb_record.blockSignals(False)
                self._config.monitor.record_to_file = False
            self._rec_status.setText(f"Not recording. Folder: {self.record_folder()}")
            self._rec_status.setStyleSheet("")

    def _save_log(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Monitor Log", "nmea_log.txt", "Text Files (*.txt)"
        )
        if path:
            try:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(self._log.toPlainText())
            except Exception as e:
                from PySide6.QtWidgets import QMessageBox
                QMessageBox.warning(self, "Save Failed", str(e))
