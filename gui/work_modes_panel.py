"""
Work Modes & Routines Manager dialog for VISION.

Themed dynamically with `gui/neuron_theme.py` (`holo-amber` / `neuron` / `arc-cyan`)
so Yathish can create, edit, delete, and run custom setups (apps, VS Code folders,
brightness, pause media, ambient sound, Dynamic Island size) and the 3 built-in
editable routines (`Coding Mode`, `Night Mode`, `Wrap Up`).
"""
from __future__ import annotations

import threading
from typing import Any, Callable, Optional

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.ambient_audio import AVAILABLE_SOUNDS
from gui.neuron_theme import (
    NEURON_THEME,
    build_button_stylesheet,
    build_dialog_stylesheet,
    build_input_stylesheet,
    mono_font,
    ui_font,
)
from memory.work_modes import (
    delete_mode,
    is_windows_abs_path,
    list_modes,
    parse_folder_entry,
    save_mode,
    strip_path_quotes,
)


class WorkModesDialog(QDialog):
    """PyQt6 editor & runner for VISION Work Modes and workflow routines."""

    run_requested = pyqtSignal(str)
    _run_done_sig = pyqtSignal(str)

    def __init__(
        self,
        theme: dict[str, str] | None = None,
        on_run: Optional[Callable[[str], Any]] = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._theme = dict(theme or NEURON_THEME)
        self._on_run = on_run
        self._modes: list[dict[str, Any]] = []
        self._run_done_sig.connect(self._on_run_finished)

        self.setWindowTitle("VISION — Work Modes & Routines")
        self.setMinimumSize(660, 520)
        self.resize(700, 540)

        root = QHBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(12)

        # Left column: mode list + action buttons
        left = QVBoxLayout()
        left.setSpacing(8)
        lbl_list = QLabel("SAVED MODES")
        lbl_list.setFont(mono_font(9, bold=True))
        left.addWidget(lbl_list)

        self._list = QListWidget()
        self._list.setFont(ui_font(10))
        self._list.currentRowChanged.connect(self._on_select)
        left.addWidget(self._list, stretch=1)

        lbtns = QHBoxLayout()
        lbtns.setSpacing(6)
        self._new_btn = QPushButton("NEW")
        self._del_btn = QPushButton("DELETE")
        self._run_btn = QPushButton("RUN MODE")
        for b in (self._new_btn, self._del_btn, self._run_btn):
            b.setFixedHeight(30)
            b.setFont(mono_font(8, bold=True))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
        self._new_btn.clicked.connect(self._new_mode)
        self._del_btn.clicked.connect(self._delete_current)
        self._run_btn.clicked.connect(self._run_current)
        lbtns.addWidget(self._new_btn)
        lbtns.addWidget(self._del_btn)
        lbtns.addWidget(self._run_btn)
        left.addLayout(lbtns)
        root.addLayout(left, stretch=2)

        # Right column: editor fields
        right = QVBoxLayout()
        right.setSpacing(7)
        hdr = QLabel("MODE SETTINGS")
        hdr.setFont(mono_font(9, bold=True))
        right.addWidget(hdr)

        def _row_label(text: str) -> QLabel:
            lb = QLabel(text)
            lb.setFont(mono_font(8))
            return lb

        right.addWidget(_row_label("Name"))
        self._name_in = QLineEdit()
        self._name_in.setPlaceholderText("e.g. Thrisus Mode")
        right.addWidget(self._name_in)

        right.addWidget(_row_label("Apps (comma-separated, focus-first)"))
        self._apps_in = QLineEdit()
        self._apps_in.setPlaceholderText("e.g. VS Code, Chrome, WhatsApp")
        right.addWidget(self._apps_in)

        right.addWidget(_row_label("VS Code Folders (full path or root:folder, comma-separated)"))
        self._folders_in = QLineEdit()
        self._folders_in.setPlaceholderText("e.g. D:\\VISION\\VISION, desktop:3MAN")
        right.addWidget(self._folders_in)

        files_hdr = QHBoxLayout()
        files_hdr.addWidget(_row_label("Files / PDFs (one per line or Browse)"))
        files_hdr.addStretch(1)
        self._browse_files_btn = QPushButton("BROWSE PDF / FILE")
        self._browse_files_btn.setFixedHeight(24)
        self._browse_files_btn.setFont(mono_font(7, bold=True))
        self._browse_files_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._browse_files_btn.clicked.connect(self._browse_files)
        files_hdr.addWidget(self._browse_files_btn)
        right.addLayout(files_hdr)

        self._files_in = QPlainTextEdit()
        self._files_in.setPlaceholderText("e.g. C:\\Users\\YATHISH\\OneDrive\\Desktop\\Report.pdf")
        self._files_in.setFixedHeight(64)
        self._files_in.setFont(mono_font(8))
        right.addWidget(self._files_in)

        bri_row = QHBoxLayout()
        self._bri_chk = QCheckBox("Set Brightness (%)")
        self._bri_chk.setFont(ui_font(9))
        self._bri_spin = QSpinBox()
        self._bri_spin.setRange(0, 100)
        self._bri_spin.setValue(75)
        self._bri_chk.toggled.connect(self._bri_spin.setEnabled)
        self._bri_spin.setEnabled(False)
        bri_row.addWidget(self._bri_chk)
        bri_row.addWidget(self._bri_spin)
        bri_row.addStretch(1)
        right.addLayout(bri_row)

        opts_row = QHBoxLayout()
        opts_row.setSpacing(10)
        self._amb_combo = QComboBox()
        self._amb_combo.addItems(list(AVAILABLE_SOUNDS))
        self._island_combo = QComboBox()
        self._island_combo.addItems(["(unchanged)", "small", "medium", "large"])
        opts_row.addWidget(_row_label("Ambient:"))
        opts_row.addWidget(self._amb_combo, stretch=1)
        opts_row.addWidget(_row_label("Island:"))
        opts_row.addWidget(self._island_combo, stretch=1)
        right.addLayout(opts_row)

        self._pause_chk = QCheckBox("Pause active media")
        self._close_np_chk = QCheckBox("Close Notepad")
        self._clear_clip_chk = QCheckBox("Clear non-pinned clipboard")
        for ck in (self._pause_chk, self._close_np_chk, self._clear_clip_chk):
            ck.setFont(ui_font(9))
            right.addWidget(ck)

        right.addStretch(1)

        save_row = QHBoxLayout()
        self._status_lbl = QLabel("")
        self._status_lbl.setFont(mono_font(8))
        save_row.addWidget(self._status_lbl, stretch=1)
        self._save_btn = QPushButton("SAVE MODE")
        self._save_btn.setFixedHeight(32)
        self._save_btn.setFont(mono_font(8, bold=True))
        self._save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._save_btn.clicked.connect(self._save_current)
        save_row.addWidget(self._save_btn)
        right.addLayout(save_row)

        root.addLayout(right, stretch=3)

        self.apply_theme(self._theme)
        self.reload_modes()

    def apply_theme(self, theme: dict[str, str]) -> None:
        self._theme = dict(theme)
        self.setStyleSheet(build_dialog_stylesheet(self._theme, "WorkModesDialog", radius=10))
        in_css = build_input_stylesheet(self._theme, radius=5)
        for inp in (self._name_in, self._apps_in, self._folders_in):
            inp.setStyleSheet(in_css)
        self._files_in.setStyleSheet(
            f"QPlainTextEdit {{ background: {self._theme['BG']}; color: {self._theme['TEXT']}; "
            f"border: 1px solid {self._theme['BORDER']}; border-radius: 5px; padding: 4px 6px; }}"
        )
        self._browse_files_btn.setStyleSheet(build_button_stylesheet(self._theme, "utility", radius=4, padding="0 8px"))
        self._new_btn.setStyleSheet(build_button_stylesheet(self._theme, "utility", radius=5, padding="0 8px"))
        self._del_btn.setStyleSheet(build_button_stylesheet(self._theme, "danger", radius=5, padding="0 8px"))
        self._run_btn.setStyleSheet(build_button_stylesheet(self._theme, "success", radius=5, padding="0 10px"))
        self._save_btn.setStyleSheet(build_button_stylesheet(self._theme, "primary", radius=5, padding="0 14px"))
        self._status_lbl.setStyleSheet(f"color: {self._theme['PRI']}; background: transparent;")

    def reload_modes(self, select_name: str = "") -> None:
        self._modes = list_modes()
        self._list.blockSignals(True)
        self._list.clear()
        sel_idx = 0
        for i, m in enumerate(self._modes):
            item = QListWidgetItem(m["name"])
            self._list.addItem(item)
            if select_name and m["name"].lower() == select_name.lower():
                sel_idx = i
        self._list.blockSignals(False)
        if self._modes:
            self._list.setCurrentRow(sel_idx)
            self._populate(self._modes[sel_idx])
        else:
            self._new_mode()

    def _on_select(self, row: int) -> None:
        if 0 <= row < len(self._modes):
            self._populate(self._modes[row])

    def _populate(self, mode: dict[str, Any]) -> None:
        self._name_in.setText(str(mode.get("name", "")))
        self._apps_in.setText(", ".join(mode.get("apps", [])))
        fparts = []
        for f in mode.get("vscode_folders", []):
            rh = strip_path_quotes(f.get("root_hint", ""))
            fl = strip_path_quotes(f.get("folder", ""))
            if is_windows_abs_path(fl) or not rh:
                fparts.append(fl)
            else:
                fparts.append(f"{rh}:{fl}")
        self._folders_in.setText(", ".join(fparts))
        self._files_in.setPlainText("\n".join(strip_path_quotes(p) for p in mode.get("files", []) if strip_path_quotes(p)))

        bri = mode.get("brightness", None)
        if bri is not None:
            self._bri_chk.setChecked(True)
            self._bri_spin.setValue(int(bri))
        else:
            self._bri_chk.setChecked(False)

        amb = str(mode.get("ambient_sound", "off") or "off")
        idx_a = self._amb_combo.findText(amb)
        self._amb_combo.setCurrentIndex(max(0, idx_a))

        imode = str(mode.get("island_mode", "") or "")
        idx_i = self._island_combo.findText(imode if imode else "(unchanged)")
        self._island_combo.setCurrentIndex(max(0, idx_i))

        self._pause_chk.setChecked(bool(mode.get("pause_media", False)))
        self._close_np_chk.setChecked(bool(mode.get("close_notepad", False)))
        self._clear_clip_chk.setChecked(bool(mode.get("clear_unpinned_clipboard", False)))
        self._status_lbl.setText("")

    def _new_mode(self) -> None:
        self._list.clearSelection()
        self._populate({
            "name": "",
            "apps": [],
            "vscode_folders": [],
            "files": [],
            "brightness": None,
            "ambient_sound": "off",
            "island_mode": "",
            "pause_media": False,
            "close_notepad": False,
            "clear_unpinned_clipboard": False,
        })
        self._name_in.setFocus()

    def _browse_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Select PDFs or Files for Work Mode",
            "",
            "Documents (*.pdf *.docx *.xlsx *.pptx *.txt *.md);;All Files (*.*)",
        )
        if not paths:
            return
        existing = [strip_path_quotes(ln) for ln in self._files_in.toPlainText().splitlines() if strip_path_quotes(ln)]
        seen = {p.lower() for p in existing}
        for p in paths:
            clean = strip_path_quotes(p)
            if clean and clean.lower() not in seen:
                existing.append(clean)
                seen.add(clean.lower())
        self._files_in.setPlainText("\n".join(existing))

    def _gather(self) -> dict[str, Any]:
        apps = [a.strip() for a in self._apps_in.text().split(",") if a.strip()]
        folders: list[dict[str, str]] = []
        for token in self._folders_in.text().split(","):
            parsed = parse_folder_entry(token)
            if parsed is not None:
                folders.append(parsed)
        files = [strip_path_quotes(ln) for ln in self._files_in.toPlainText().splitlines() if strip_path_quotes(ln)]
        imode_txt = self._island_combo.currentText()
        return {
            "name": self._name_in.text().strip(),
            "apps": apps,
            "vscode_folders": folders,
            "files": files,
            "brightness": self._bri_spin.value() if self._bri_chk.isChecked() else None,
            "ambient_sound": self._amb_combo.currentText(),
            "island_mode": "" if imode_txt == "(unchanged)" else imode_txt,
            "pause_media": self._pause_chk.isChecked(),
            "close_notepad": self._close_np_chk.isChecked(),
            "clear_unpinned_clipboard": self._clear_clip_chk.isChecked(),
            "toast_summary": True,
        }

    def _save_current(self) -> None:
        data = self._gather()
        if not data["name"]:
            self._status_lbl.setText("Enter a mode name first.")
            return
        saved = save_mode(data)
        self.reload_modes(select_name=saved["name"])
        self._status_lbl.setText(f"Saved '{saved['name']}'.")

    def _delete_current(self) -> None:
        name = self._name_in.text().strip()
        if not name:
            return
        if self.isVisible():
            ans = QMessageBox.question(
                self,
                "Delete Mode",
                f"Delete work mode '{name}'?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return
        if delete_mode(name):
            self.reload_modes()
            self._status_lbl.setText(f"Deleted '{name}'.")

    def _on_run_finished(self, summary: str) -> None:
        short = (summary or "Done.").strip()
        if len(short) > 48:
            short = short[:45] + "..."
        self._status_lbl.setText(short)
        self._run_btn.setEnabled(True)

    def _run_current(self) -> None:
        name = self._name_in.text().strip()
        if not name:
            self._status_lbl.setText("Select or save a mode first.")
            return
        self.run_requested.emit(name)
        self._status_lbl.setText(f"Running '{name}'...")
        if self._on_run is None:
            return
        self._run_btn.setEnabled(False)
        cb = self._on_run

        def _worker() -> None:
            try:
                res = cb(name)
                msg = str(res) if res else f"Finished '{name}'."
            except Exception as exc:
                msg = f"Failed: {exc}"
            self._run_done_sig.emit(msg)

        threading.Thread(
            target=_worker,
            name=f"vision-mode-{name[:20]}",
            daemon=True,
        ).start()
