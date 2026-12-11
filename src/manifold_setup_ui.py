"""Add-manifold wizard: display name, auto folder ID, template/spreadsheet import, and in-app Rule/ROI setup."""
from __future__ import annotations

import json
import os
import shutil
from functools import partial
from typing import Any, Dict, List, Optional, Set

from PyQt6.QtWidgets import (
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QComboBox,
    QVBoxLayout,
    QWidget,
)
from PyQt6.QtCore import Qt, QThread, pyqtSignal

from capture_profile import load_capture_profile
from config_loader import (
    load_manifold_registry_entries,
    load_all_cameras_from_file,
    save_manifold_registry_entries,
    list_config_subdirs_with_rules,
    slug_manifold_folder_id,
    unique_manifold_folder_id,
    validate_manifold_folder_id,
    face_roi_basename,
    mark_setup_complete,
)
from connectivity_rules_io import (
    INSPECTION_WORKBOOK_NAME,
    inject_inspection_template,
    load_rules_file,
    roi_names_by_face,
    rules_from_spreadsheet,
    save_rules_atomic,
    uniquify_rule_ids,
    unknown_holes_vs_rois,
    write_connections_workbook,
)
from session_overlay import SessionBusyOverlay
from ui_theme import build_stylesheet, get_theme, theme_tokens

BLANK_TEMPLATE = "__blank__"
IMPORT_SPREADSHEET = "__xlsx__"


def _repolish(widget: QWidget) -> None:
    st = widget.style()
    if st is not None:
        st.unpolish(widget)
        st.polish(widget)


class _ManifoldDiskWorker(QThread):
    """Create manifold folder, workbook, rules, ROI stubs, and registry entry off the GUI thread."""

    succeeded = pyqtSignal(int)
    warnings_found = pyqtSignal(list)
    failed = pyqtSignal(str)

    def __init__(
        self,
        config_dir: str,
        display: str,
        folder_id: str,
        template: str,
        xlsx_path: str = "",
        parent=None,
    ):
        super().__init__(parent)
        self._config_dir = config_dir
        self._display = display
        self._folder_id = folder_id
        self._template = template
        self._xlsx_path = xlsx_path

    def run(self) -> None:
        dest_dir = os.path.join(self._config_dir, self._folder_id)
        created_dir = False
        apply_legacy = self._folder_id.strip().upper() == "DALIA"
        try:
            os.makedirs(dest_dir, exist_ok=False)
            created_dir = True
            rule_count = 0
            dest_rules = os.path.join(dest_dir, "connectivity_rules.json")
            dest_sheet = os.path.join(dest_dir, INSPECTION_WORKBOOK_NAME)

            if self._template == BLANK_TEMPLATE:
                rule_count = inject_inspection_template(dest_dir, self._config_dir)
            elif self._template == IMPORT_SPREADSHEET and self._xlsx_path:
                # Parse the source file directly so .csv, .xlsm, and .xlsx all work reliably.
                rules, parsed = rules_from_spreadsheet(
                    self._xlsx_path,
                    apply_legacy_aliases=apply_legacy,
                )
                if parsed.errors and not rules:
                    raise ValueError("\n".join(parsed.errors))
                if not rules:
                    raise ValueError(
                        "The selected inspection sheet has no usable rows.\n"
                        "Fill at least one row on the HOLE OPEN sheet or choose 'Blank standard sheet'."
                    )
                clean_rules = uniquify_rule_ids(rules, apply_legacy_aliases=apply_legacy)
                save_rules_atomic(
                    dest_rules,
                    clean_rules,
                    backup=False,
                    apply_legacy_aliases=apply_legacy,
                )
                # Always write normalized standard 5-column workbook so .xlsx and .json never drift
                write_connections_workbook(
                    dest_sheet,
                    clean_rules,
                    apply_legacy_aliases=apply_legacy,
                )
                rule_count = len(clean_rules)
                if parsed.errors:
                    self.warnings_found.emit(list(parsed.errors))
            else:
                src_dir = os.path.join(self._config_dir, self._template)
                src_rules = os.path.join(src_dir, "connectivity_rules.json")
                if os.path.isfile(src_rules):
                    shutil.copy2(src_rules, dest_rules)
                    with open(dest_rules, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    rules_list = data.get("rules") or []
                    rule_count = len(rules_list)
                    # Write a fresh standard 5-column workbook with latest dropdowns & SOP
                    write_connections_workbook(
                        dest_sheet,
                        rules_list,
                        apply_legacy_aliases=apply_legacy,
                    )
                else:
                    src_sheet = os.path.join(src_dir, INSPECTION_WORKBOOK_NAME)
                    if not os.path.isfile(src_sheet):
                        src_sheet = os.path.join(src_dir, "dalia_manifold_inspection.xlsx")
                    rules, parsed = rules_from_spreadsheet(
                        src_sheet,
                        apply_legacy_aliases=apply_legacy,
                    )
                    if parsed.errors and not rules:
                        raise ValueError("\n".join(parsed.errors))
                    clean_rules = uniquify_rule_ids(rules, apply_legacy_aliases=apply_legacy)
                    save_rules_atomic(
                    dest_rules,
                    clean_rules,
                    backup=False,
                    apply_legacy_aliases=apply_legacy,
                )
                    write_connections_workbook(
                        dest_sheet,
                        clean_rules,
                        apply_legacy_aliases=apply_legacy,
                    )
                    rule_count = len(clean_rules)

            profile = load_capture_profile(self._config_dir)
            calib_w = int(profile.get("width") or 1280)
            calib_h = int(profile.get("height") or 800)
            empty_rois = {
                "calib_width": calib_w,
                "calib_height": calib_h,
                "circles": [],
            }
            for face in "ABCDEF":
                base = face_roi_basename(face)
                p = os.path.join(dest_dir, base)
                if not os.path.isfile(p):
                    with open(p, "w", encoding="utf-8") as handle:
                        json.dump(empty_rois, handle, indent=2)
                        handle.write("\n")

            entries = load_manifold_registry_entries(self._config_dir)
            entries.append({"label": self._display, "folder": self._folder_id})
            save_manifold_registry_entries(self._config_dir, entries)
            mark_setup_complete(self._config_dir, False, self._display)
            self.succeeded.emit(rule_count)
        except Exception as e:
            if created_dir and os.path.isdir(dest_dir):
                shutil.rmtree(dest_dir, ignore_errors=True)
            self.failed.emit(str(e))


class AddManifoldDialog(QDialog):
    """
    Create config/<folder>/. Supports starting from:
    - Blank standard inspection sheet (with exportable template & HOW TO FILL SOP)
    - Importing a filled Excel (.xlsx / .xlsm / .csv) inspection sheet directly
    - Copying an existing manifold's rules
    And opens the in-app Hole Connections and ROI Editor directly.
    """

    def __init__(
        self,
        config_dir: str,
        project_root: str,
        cameras_file: str,
        stylesheet: str = "",
        parent=None,
    ):
        super().__init__(parent)
        self._config_dir = os.path.abspath(config_dir)
        self._project_root = os.path.abspath(project_root)
        self._cameras_file = os.path.abspath(cameras_file)
        self._stylesheet = stylesheet or build_stylesheet(get_theme())
        self.created_label: Optional[str] = None
        self._created_folder: Optional[str] = None
        self._created_rule_count: int = 0
        self._import_warnings: List[str] = []
        self._disk_worker: Optional[_ManifoldDiskWorker] = None
        self._import_xlsx_path: str = ""
        self._folder_user_edited = False

        self.setWindowTitle("Add manifold")
        self.setMinimumSize(580, 580)
        self.resize(600, 620)
        self.setStyleSheet(self._stylesheet)

        self._cameras: List[Dict[str, Any]] = load_all_cameras_from_file(self._cameras_file)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        # Header + Export blank template button
        top_row = QHBoxLayout()
        top_row.setSpacing(10)
        top_lbl = QLabel(
            "Create a new manifold folder with its own Excel check sheet, engine rules, and 6 face ROI files."
        )
        top_lbl.setWordWrap(True)
        top_lbl.setObjectName("pageSubtitle")
        top_row.addWidget(top_lbl, stretch=1)
        self.btn_export_template = QPushButton("Export blank template (.xlsx)…")
        self.btn_export_template.setObjectName("pageSecondary")
        self.btn_export_template.setToolTip(
            "Save a blank HOLE OPEN Excel workbook with face dropdowns and the step-by-step HOW TO FILL SOP."
        )
        self.btn_export_template.clicked.connect(self._on_export_template)
        top_row.addWidget(self.btn_export_template)
        root.addLayout(top_row)

        # Primary input form: Display name * + collapsible advanced Config folder ID
        form = QFormLayout()
        form.setSpacing(8)
        form.setHorizontalSpacing(14)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        lbl_name = QLabel("Display name *")
        lbl_name.setObjectName("formLabel")
        self.edit_name = QLineEdit()
        self.edit_name.setMinimumHeight(32)
        self.edit_name.setPlaceholderText("e.g. Plant 8 — Line B")
        self.edit_name.textChanged.connect(self._on_name_changed)
        form.addRow(lbl_name, self.edit_name)

        # Auto-slugged folder preview + optional advanced override toggle
        slug_row_widget = QWidget()
        slug_row = QHBoxLayout(slug_row_widget)
        slug_row.setContentsMargins(0, 0, 0, 0)
        slug_row.setSpacing(8)
        self.lbl_folder_preview = QLabel("config/Manifold/")
        self.lbl_folder_preview.setObjectName("monoValue")
        self.btn_toggle_folder = QPushButton("Customize folder ID")
        self.btn_toggle_folder.setObjectName("pageGhost")
        self.btn_toggle_folder.setCheckable(True)
        self.btn_toggle_folder.toggled.connect(self._on_toggle_folder_editor)
        slug_row.addWidget(self.lbl_folder_preview, stretch=1)
        slug_row.addWidget(self.btn_toggle_folder)
        lbl_path = QLabel("Config folder")
        lbl_path.setObjectName("formLabel")
        form.addRow(lbl_path, slug_row_widget)

        self._folder_edit_row = QWidget()
        fer = QHBoxLayout(self._folder_edit_row)
        fer.setContentsMargins(0, 0, 0, 0)
        fer.setSpacing(8)
        self.edit_folder = QLineEdit()
        self.edit_folder.setMinimumHeight(30)
        self.edit_folder.setPlaceholderText("Auto from name (e.g. Plant_8_Line_B)")
        self.edit_folder.textEdited.connect(self._on_folder_edited)
        fer.addWidget(self.edit_folder, stretch=1)
        self._lbl_folder_adv = QLabel("Folder ID *")
        self._lbl_folder_adv.setObjectName("formLabel")
        form.addRow(self._lbl_folder_adv, self._folder_edit_row)
        self._lbl_folder_adv.hide()
        self._folder_edit_row.hide()

        root.addLayout(form)

        # Rule source selector
        lbl_src = QLabel("Start rules from")
        lbl_src.setObjectName("formLabel")
        root.addWidget(lbl_src)

        self.combo_template = QComboBox()
        self.combo_template.setObjectName("pageCombo")
        self._reload_templates_combo()
        self.combo_template.currentIndexChanged.connect(self._on_template_source_changed)
        root.addWidget(self.combo_template)

        self._xlsx_row_widget = QWidget()
        xlsx_row = QHBoxLayout(self._xlsx_row_widget)
        xlsx_row.setContentsMargins(0, 0, 0, 0)
        xlsx_row.setSpacing(8)
        self.edit_xlsx_path = QLineEdit()
        self.edit_xlsx_path.setReadOnly(True)
        self.edit_xlsx_path.setMinimumHeight(30)
        self.edit_xlsx_path.setPlaceholderText("Choose a filled .xlsx or .csv inspection sheet…")
        self.btn_browse_xlsx = QPushButton("Browse sheet…")
        self.btn_browse_xlsx.setObjectName("pageSecondary")
        self.btn_browse_xlsx.clicked.connect(self._on_browse_xlsx)
        xlsx_row.addWidget(self.edit_xlsx_path, stretch=1)
        xlsx_row.addWidget(self.btn_browse_xlsx)
        self._xlsx_row_widget.hide()
        root.addWidget(self._xlsx_row_widget)

        self.source_hint_lbl = QLabel("")
        self.source_hint_lbl.setWordWrap(True)
        self.source_hint_lbl.setObjectName("pageHint")
        root.addWidget(self.source_hint_lbl)

        self.btn_create = QPushButton("Create manifold on disk")
        self.btn_create.setObjectName("pagePrimary")
        self.btn_create.setMinimumHeight(34)
        self.btn_create.clicked.connect(self._on_create)
        root.addWidget(self.btn_create)

        self.status_lbl = QLabel(
            "Enter a display name and choose a rule source, then click Create manifold on disk."
        )
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setObjectName("pageHint")
        root.addWidget(self.status_lbl)

        # Compact "Files to create" & post-create setup checklist (matches layout.md Modal 10)
        checklist_box = QGroupBox("Files to create && next steps")
        cl = QVBoxLayout(checklist_box)
        cl.setContentsMargins(12, 16, 12, 12)
        cl.setSpacing(8)

        self.chk_sheet_lbl = QLabel("[ ]  manifold_inspection.xlsx — HOLE OPEN sheet + HOW TO FILL SOP")
        self.chk_sheet_lbl.setObjectName("monoValue")
        self.chk_rules_lbl = QLabel("[ ]  connectivity_rules.json — Inspection engine rules")
        self.chk_rules_lbl.setObjectName("monoValue")
        self.chk_rois_lbl = QLabel("[ ]  hole_positions_cam0..5.json — 6 face ROI stubs (Faces A–F)")
        self.chk_rois_lbl.setObjectName("monoValue")
        cl.addWidget(self.chk_sheet_lbl)
        cl.addWidget(self.chk_rules_lbl)
        cl.addWidget(self.chk_rois_lbl)

        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setFixedHeight(1)
        sep.setStyleSheet(f"background-color: {theme_tokens()['border']}; border: none;")
        cl.addWidget(sep)

        action_row = QHBoxLayout()
        action_row.setSpacing(8)
        self.btn_open_rules = QPushButton("1. Edit / Load Hole Connections…")
        self.btn_open_rules.setObjectName("pageSecondary")
        self.btn_open_rules.setMinimumHeight(32)
        self.btn_open_rules.setEnabled(False)
        self.btn_open_rules.clicked.connect(self._on_open_rule_editor)
        self.btn_open_rois = QPushButton("2. Place Hole ROIs (Faces A–F)…")
        self.btn_open_rois.setObjectName("pageSecondary")
        self.btn_open_rois.setMinimumHeight(32)
        self.btn_open_rois.setEnabled(False)
        self.btn_open_rois.clicked.connect(self._on_open_roi_editor)
        action_row.addWidget(self.btn_open_rules)
        action_row.addWidget(self.btn_open_rois)
        cl.addLayout(action_row)
        root.addWidget(checklist_box)
        root.addStretch(1)

        footer = QHBoxLayout()
        footer.addStretch(1)
        self.btn_close = QPushButton("Close")
        self.btn_close.setObjectName("pageGhost")
        self.btn_close.clicked.connect(self._on_close_clicked)
        footer.addWidget(self.btn_close)
        root.addLayout(footer)

        self._overlay = SessionBusyOverlay(self)
        self._on_template_source_changed()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "_overlay") and self._overlay is not None:
            self._overlay.setGeometry(self.rect())

    def _reload_templates_combo(self):
        self.combo_template.clear()
        self.combo_template.addItem("Blank standard sheet (HOLE OPEN template)", userData=BLANK_TEMPLATE)
        self.combo_template.addItem("Import filled Excel / CSV sheet (.xlsx, .csv)…", userData=IMPORT_SPREADSHEET)
        for name in list_config_subdirs_with_rules(self._config_dir):
            self.combo_template.addItem(f"Copy existing manifold ({name})", userData=name)

    def _on_toggle_folder_editor(self, checked: bool) -> None:
        self._lbl_folder_adv.setVisible(checked)
        self._folder_edit_row.setVisible(checked)
        self.btn_toggle_folder.setText("Hide folder ID" if checked else "Customize folder ID")

    def _on_template_source_changed(self) -> None:
        mode = self.combo_template.currentData()
        is_xlsx = mode == IMPORT_SPREADSHEET
        self._xlsx_row_widget.setVisible(is_xlsx)
        if mode == BLANK_TEMPLATE:
            self.source_hint_lbl.setText(
                "Starts with 0 rules. Add or load Hole Connections before starting live inspection."
            )
        elif is_xlsx:
            self.source_hint_lbl.setText(
                "Imports rules immediately from a filled .xlsx, .xlsm, or .csv sheet (see Export blank template for the SOP)."
            )
        else:
            self.source_hint_lbl.setText(
                f"Copies rules from '{mode}' into a new folder with a fresh standard Excel sheet and empty ROI stubs."
            )

    def _on_browse_xlsx(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select filled manifold inspection sheet",
            self._project_root,
            "Spreadsheets (*.xlsx *.xlsm *.csv);;Excel (*.xlsx *.xlsm);;CSV (*.csv)",
        )
        if path:
            self._import_xlsx_path = path
            self.edit_xlsx_path.setText(path)
            self.edit_xlsx_path.setProperty("missing", "false")
            _repolish(self.edit_xlsx_path)

    def _on_export_template(self) -> None:
        default_dst = os.path.join(self._project_root, "manifold_inspection_template.xlsx")
        dst, _ = QFileDialog.getSaveFileName(
            self,
            "Export blank manifold inspection Excel template",
            default_dst,
            "Excel Workbook (*.xlsx)",
        )
        if not dst:
            return
        if not dst.lower().endswith(".xlsx"):
            dst += ".xlsx"
        try:
            # Write directly to destination — never mutates install/config directory.
            write_connections_workbook(dst, [])
        except Exception as exc:
            QMessageBox.critical(self, "Export template", f"Could not save template:\n{exc}")
            return
        QMessageBox.information(
            self,
            "Template exported",
            f"Saved blank template to:\n{dst}\n\n"
            "It includes:\n"
            "• HOLE OPEN sheet with dropdowns for Manual (YES) and Insert View (A–F, A-E, A-F, B-C, C-F)\n"
            "• Step-by-step HOW TO FILL SOP tab.",
        )

    def _on_name_changed(self, text: str):
        if text.strip():
            self.edit_name.setProperty("missing", "false")
            _repolish(self.edit_name)
        if not self._folder_user_edited:
            slug = (
                unique_manifold_folder_id(self._config_dir, text)
                if text.strip()
                else slug_manifold_folder_id(text)
            )
            self.edit_folder.blockSignals(True)
            self.edit_folder.setText(slug)
            self.edit_folder.blockSignals(False)
            self.lbl_folder_preview.setText(f"config/{slug}/")

    def _on_folder_edited(self, text: str) -> None:
        self._folder_user_edited = True
        self.edit_folder.setProperty("missing", "false")
        _repolish(self.edit_folder)
        clean = text.strip() or "Manifold"
        self.lbl_folder_preview.setText(f"config/{clean}/")

    def _set_missing(self, widget: QLineEdit) -> None:
        widget.setProperty("missing", "true")
        _repolish(widget)
        widget.setFocus()

    def _existing_folder_names_lower(self) -> Set[str]:
        names: Set[str] = set()
        if os.path.isdir(self._config_dir):
            try:
                for entry in os.listdir(self._config_dir):
                    names.add(entry.lower())
            except OSError:
                pass
        return names

    def _on_create(self):
        display = self.edit_name.text().strip()
        folder_id = self.edit_folder.text().strip()
        if not display:
            self._set_missing(self.edit_name)
            QMessageBox.warning(self, "Add manifold", "Enter a display name.")
            return
        ok, err = validate_manifold_folder_id(folder_id)
        if not ok:
            self.btn_toggle_folder.setChecked(True)
            self._set_missing(self.edit_folder)
            QMessageBox.warning(self, "Add manifold", err)
            return

        template = self.combo_template.currentData()
        if template == IMPORT_SPREADSHEET:
            if not self._import_xlsx_path or not os.path.isfile(self._import_xlsx_path):
                self._set_missing(self.edit_xlsx_path)
                QMessageBox.warning(self, "Add manifold", "Select an Excel or CSV inspection sheet to import.")
                return
        elif template != BLANK_TEMPLATE:
            src_rules = os.path.join(self._config_dir, str(template), "connectivity_rules.json")
            if not os.path.isfile(src_rules):
                QMessageBox.critical(self, "Add manifold", f"Missing template rules:\n{src_rules}")
                return

        entries = load_manifold_registry_entries(self._config_dir)
        if any(str(e.get("label", "")).strip().lower() == display.lower() for e in entries):
            self._set_missing(self.edit_name)
            QMessageBox.warning(self, "Add manifold", "A manifold with this display name already exists.")
            return
        if any(str(e.get("folder", "")).strip().lower() == folder_id.lower() for e in entries):
            self.btn_toggle_folder.setChecked(True)
            self._set_missing(self.edit_folder)
            QMessageBox.warning(self, "Add manifold", "This folder ID is already used by another manifold entry.")
            return

        dest_dir = os.path.join(self._config_dir, folder_id)
        if os.path.exists(dest_dir) or folder_id.lower() in self._existing_folder_names_lower():
            self.btn_toggle_folder.setChecked(True)
            self._set_missing(self.edit_folder)
            QMessageBox.warning(self, "Add manifold", f"A config folder with this ID already exists:\n{dest_dir}")
            return

        if self._disk_worker is not None and self._disk_worker.isRunning():
            return

        self.btn_create.setEnabled(False)
        self.btn_close.setEnabled(False)
        self.status_lbl.setText("Creating folder and supporting files…")
        if hasattr(self, "_overlay") and self._overlay is not None:
            self._overlay.show_message("Creating manifold", f"Writing config/{folder_id}/…")

        self._import_warnings = []
        self._disk_worker = _ManifoldDiskWorker(
            self._config_dir,
            display,
            folder_id,
            template,
            self._import_xlsx_path,
            self,
        )
        self._disk_worker.warnings_found.connect(self._on_import_warnings)
        self._disk_worker.succeeded.connect(
            partial(self._on_create_disk_done, display, folder_id)
        )
        self._disk_worker.failed.connect(self._on_create_disk_failed)
        self._disk_worker.finished.connect(self._disk_worker.deleteLater)
        self._disk_worker.start()

    def _lock_setup_inputs(self) -> None:
        for w in (
            self.edit_name,
            self.edit_folder,
            self.btn_toggle_folder,
            self.combo_template,
            self.edit_xlsx_path,
            self.btn_browse_xlsx,
            self.btn_create,
        ):
            w.setEnabled(False)

    def _refresh_post_create_status(self) -> None:
        if not self._created_folder:
            return
        folder = self._created_folder
        rules_path = os.path.join(self._config_dir, folder, "connectivity_rules.json")
        rules = load_rules_file(rules_path)
        rois = roi_names_by_face(self._config_dir, folder)
        missing = unknown_holes_vs_rois(rules, rois)
        self._created_rule_count = len(rules)
        total_drawn = sum(len(v) for v in rois.values())

        self.chk_sheet_lbl.setText(f"[✓]  config/{folder}/{INSPECTION_WORKBOOK_NAME}")
        if rules:
            self.chk_rules_lbl.setText(
                f"[✓]  config/{folder}/connectivity_rules.json ({len(rules)} rule(s))"
            )
        else:
            self.chk_rules_lbl.setText(
                f"[!]  config/{folder}/connectivity_rules.json (0 rules — load or add rules in Step 1)"
            )
        if rules and not missing:
            self.chk_rois_lbl.setText(
                f"[✓]  config/{folder}/hole_positions_cam0..5.json ({total_drawn} ROI(s) — all rule holes placed)"
            )
        elif rules:
            self.chk_rois_lbl.setText(
                f"[ ]  config/{folder}/hole_positions_cam0..5.json ({total_drawn} placed, {len(missing)} missing)"
            )
        else:
            self.chk_rois_lbl.setText(
                f"[ ]  config/{folder}/hole_positions_cam0..5.json (6 empty ROI stubs — add rules first)"
            )

        self.btn_open_rules.setEnabled(True)
        self.btn_open_rois.setEnabled(True)
        if not rules:
            self.status_lbl.setText(
                f"Created config/{folder}/ with 0 rules. Complete Step 1 (Hole Connections) before placing ROIs."
            )
        elif missing:
            self.status_lbl.setText(
                f"config/{folder}/ has {len(rules)} rule(s) and {len(missing)} hole(s) without an ROI. "
                "Complete Step 2 (Place Hole ROIs) or click Done to finish on Camera Setup."
            )
        else:
            self.status_lbl.setText(
                f"config/{folder}/ is ready ({len(rules)} rule(s), all ROIs placed). Click Done to return."
            )

    def _on_import_warnings(self, notes: list) -> None:
        self._import_warnings = [str(n) for n in (notes or [])]

    def _on_create_disk_done(self, display: str, folder_id: str, rule_count: int) -> None:
        if hasattr(self, "_overlay") and self._overlay is not None:
            self._overlay.clear()
        self._created_folder = folder_id
        self.created_label = display
        self._created_rule_count = rule_count
        self._lock_setup_inputs()
        self.btn_close.setEnabled(True)
        self.btn_close.setText("Done")
        self._refresh_post_create_status()
        self._disk_worker = None
        warn_block = ""
        if self._import_warnings:
            preview = "\n".join(f"• {w}" for w in self._import_warnings[:8])
            if len(self._import_warnings) > 8:
                preview += f"\n… and {len(self._import_warnings) - 8} more"
            warn_block = f"\n\nSkipped / warning rows during import:\n{preview}"
        next_step = (
            "1. Click '1. Edit / Load Hole Connections…' to load your Excel/CSV sheet or type rules.\n"
            "2. Click '2. Place Hole ROIs (Faces A–F)…' to draw hole ellipses."
            if rule_count == 0
            else "1. Review '1. Edit / Load Hole Connections…' if any edits are needed.\n"
            "2. Click '2. Place Hole ROIs (Faces A–F)…' to draw hole ellipses for each face."
        )
        QMessageBox.information(
            self,
            "Manifold created",
            f"{display}\n\nFolder: config/{folder_id}/\n"
            f"Rules loaded: {rule_count}{warn_block}\n\n"
            f"Next steps:\n{next_step}",
        )

    def _on_create_disk_failed(self, message: str) -> None:
        if hasattr(self, "_overlay") and self._overlay is not None:
            self._overlay.clear()
        self.btn_create.setEnabled(True)
        self.btn_close.setEnabled(True)
        self.status_lbl.setText("Creation failed; partial folder was cleaned up so you can retry.")
        self._disk_worker = None
        QMessageBox.critical(self, "Add manifold", message)

    def _enabled_faces(self) -> Set[str]:
        self._cameras = load_all_cameras_from_file(self._cameras_file)
        faces = {
            str(c.get("face", "")).upper()
            for c in self._cameras
            if c.get("enabled", True) and c.get("face")
        }
        return faces or set("ABCDEF")

    def _port_map_exists(self) -> bool:
        path = os.path.join(self._config_dir, "camera_port_map.json")
        if not os.path.isfile(path):
            return False
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return bool(data.get("entries"))
        except (OSError, json.JSONDecodeError):
            return False

    def _on_open_rule_editor(self) -> None:
        if not self.created_label:
            return
        from rule_editor_ui import RuleEditorDialog

        dlg = RuleEditorDialog(
            self.created_label,
            self._config_dir,
            stylesheet=self._stylesheet,
            inspection_running=False,
            available_faces=self._enabled_faces(),
            parent=self,
        )
        dlg.exec()
        self._refresh_post_create_status()

    def _on_open_roi_editor(self) -> None:
        if not self.created_label:
            return
        self._refresh_post_create_status()
        if self._created_rule_count == 0:
            QMessageBox.information(
                self,
                "Add hole connections first",
                "This manifold has 0 connectivity rules yet.\n\n"
                "Open '1. Edit / Load Hole Connections…' first so the ROI Editor knows which hole names to place on each face.",
            )
            return
        if not self._port_map_exists():
            ans = QMessageBox.question(
                self,
                "Camera faces not assigned",
                "Camera port mapping (camera_port_map.json) is not set up yet.\n\n"
                "Assign camera faces now before placing ROIs?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if ans == QMessageBox.StandardButton.Yes:
                try:
                    from camera_setup_ui import FaceAssignWizardDialog

                    wiz = FaceAssignWizardDialog(
                        self._config_dir,
                        self._stylesheet,
                        self,
                    )
                    if wiz.exec() != QDialog.DialogCode.Accepted:
                        return
                except Exception as exc:
                    QMessageBox.warning(self, "Assign camera faces", str(exc))
                    return
            else:
                return
        self._cameras = load_all_cameras_from_file(self._cameras_file)
        from roi_editor import RoiEditorDialog

        dlg = RoiEditorDialog(
            self.created_label,
            self._config_dir,
            self._cameras,
            None,
            None,
            self._stylesheet,
            self,
            setup_mode=True,
        )
        dlg.exec()
        self._refresh_post_create_status()

    def _on_close_clicked(self) -> None:
        if self.created_label and self._created_folder:
            rules = load_rules_file(
                os.path.join(self._config_dir, self._created_folder, "connectivity_rules.json")
            )
            rois = roi_names_by_face(self._config_dir, self._created_folder)
            missing = unknown_holes_vs_rois(rules, rois)
            if rules and not missing and self._port_map_exists():
                mark_setup_complete(self._config_dir, True, self.created_label)
            self.accept()
        else:
            self.reject()

    def reject(self) -> None:
        if self._disk_worker is not None and self._disk_worker.isRunning():
            return
        super().reject()

    def closeEvent(self, event) -> None:
        if self._disk_worker is not None and self._disk_worker.isRunning():
            event.ignore()
            return
        super().closeEvent(event)
