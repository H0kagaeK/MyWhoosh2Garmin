"""Modern PySide6 desktop GUI for MyWhoosh -> Garmin Connect (Edge 1040 Spoofer)."""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import threading
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from mw2gc.config import (
    DEVICE_PRESETS,
    KEYRING_GARMIN_USER,
    KEYRING_MYWHOOSH_USER,
    AppConfig,
    AppPaths,
    generate_synthetic_unit_id,
    get_secret,
    load_config,
    save_config,
    store_secret,
)
from mw2gc.garmin_uploader import GarminConnectUploader, GarminUploaderError
from mw2gc.mywhoosh_client import CloudMyWhooshHarvester, MyWhooshHarvesterError
from mw2gc.state_db import StateStore
from mw2gc.sync_service import RideCandidate, SyncLockError, SyncService, SyncSummary

PRESET_LABELS = {
    key: (
        f"{data['display_name']} (ID {data['product']})"
        if key != "custom"
        else str(data["display_name"])
    )
    for key, data in DEVICE_PRESETS.items()
}
LABEL_TO_PRESET = {v: k for k, v in PRESET_LABELS.items()}
GARMIN_ACTIVITIES_URL = "https://connect.garmin.com/modern/activities"

WARM_GREEN_PALETTE: dict[str, str] = {
    "canvas": "#F6F2E9",
    "card": "#FFFDF9",
    "card_alt": "#FAF6EE",
    "sand": "#EDE5D5",
    "sand_hover": "#E2D7C1",
    "border": "#E0D7C6",
    "text": "#232B23",
    "muted": "#666C5F",
    "green": "#2E6F40",
    "green_hover": "#245933",
    "green_dark": "#1E4C2B",
    "green_soft": "#E3F0E5",
    "amber_soft": "#FBF0DC",
    "amber_text": "#9C5710",
    "red_soft": "#FCE8E6",
    "red_text": "#A93226",
    "log_bg": "#1F2721",
    "log_fg": "#EAE5DA",
}

WARM_GREEN_QSS = f"""
QWidget {{
    font-family: "Segoe UI", sans-serif;
    color: {WARM_GREEN_PALETTE["text"]};
}}
QMainWindow, QDialog {{
    background-color: {WARM_GREEN_PALETTE["canvas"]};
}}
QFrame#HeroBanner {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 {WARM_GREEN_PALETTE["green"]},
        stop:1 #3A7E4D);
    border-radius: 16px;
}}
QLabel#HeroTitle {{
    color: #FFFDF8;
    font-size: 20px;
    font-weight: 700;
}}
QLabel#HeroSubtitle {{
    color: #DCECDD;
    font-size: 12px;
}}
QFrame#Card {{
    background-color: {WARM_GREEN_PALETTE["card"]};
    border: 1px solid {WARM_GREEN_PALETTE["border"]};
    border-radius: 14px;
}}
QFrame#StatTile {{
    background-color: {WARM_GREEN_PALETTE["card_alt"]};
    border: 1px solid {WARM_GREEN_PALETTE["border"]};
    border-radius: 12px;
}}
QLabel#CardTitle {{
    font-size: 14px;
    font-weight: 700;
    color: {WARM_GREEN_PALETTE["green_dark"]};
}}
QLabel#MutedLabel {{
    color: {WARM_GREEN_PALETTE["muted"]};
    font-size: 12px;
}}
QLabel#StatValue {{
    font-size: 19px;
    font-weight: 700;
    color: {WARM_GREEN_PALETTE["green_dark"]};
}}
QLabel#StatLabel {{
    font-size: 11px;
    color: {WARM_GREEN_PALETTE["muted"]};
    font-weight: 600;
}}
QLineEdit, QComboBox, QSpinBox {{
    background-color: #FFFFFF;
    border: 1px solid {WARM_GREEN_PALETTE["border"]};
    border-radius: 8px;
    padding: 6px 10px;
    font-size: 12px;
    min-height: 20px;
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{
    border: 1.5px solid {WARM_GREEN_PALETTE["green"]};
}}
QComboBox::drop-down {{
    border: none;
    width: 24px;
}}
QPushButton {{
    background-color: {WARM_GREEN_PALETTE["sand"]};
    color: {WARM_GREEN_PALETTE["text"]};
    border: 1px solid {WARM_GREEN_PALETTE["border"]};
    border-radius: 9px;
    padding: 7px 14px;
    font-size: 12px;
    font-weight: 600;
}}
QPushButton:hover {{
    background-color: {WARM_GREEN_PALETTE["sand_hover"]};
}}
QPushButton:disabled {{
    background-color: #EEEAE1;
    color: #9A9E94;
}}
QPushButton#PrimaryButton {{
    background-color: {WARM_GREEN_PALETTE["green"]};
    color: #FFFFFF;
    border: 1px solid {WARM_GREEN_PALETTE["green_dark"]};
    padding: 9px 18px;
    font-size: 13px;
    font-weight: 700;
}}
QPushButton#PrimaryButton:hover {{
    background-color: {WARM_GREEN_PALETTE["green_hover"]};
}}
QPushButton#PrimaryButton:disabled {{
    background-color: #9BB7A2;
    border-color: #8CA893;
    color: #F3F6F3;
}}
QPushButton#HeaderPillButton {{
    background-color: rgba(255, 253, 248, 0.18);
    color: #FFFDF8;
    border: 1px solid rgba(255, 253, 248, 0.35);
    border-radius: 14px;
    padding: 6px 13px;
    font-size: 12px;
    font-weight: 600;
}}
QPushButton#HeaderPillButton:hover {{
    background-color: rgba(255, 253, 248, 0.28);
}}
QPushButton#ChipButton {{
    background-color: {WARM_GREEN_PALETTE["card_alt"]};
    border: 1px solid {WARM_GREEN_PALETTE["border"]};
    border-radius: 13px;
    padding: 4px 11px;
    font-size: 11px;
    font-weight: 600;
}}
QPushButton#ChipButton:hover {{
    background-color: {WARM_GREEN_PALETTE["green_soft"]};
    border-color: {WARM_GREEN_PALETTE["green"]};
    color: {WARM_GREEN_PALETTE["green_dark"]};
}}
QFrame#StepperFrame {{
    background-color: #FFFFFF;
    border: 1px solid {WARM_GREEN_PALETTE["border"]};
    border-radius: 9px;
}}
QPushButton#StepperBtn {{
    background-color: {WARM_GREEN_PALETTE["sand"]};
    color: {WARM_GREEN_PALETTE["green_dark"]};
    border: none;
    border-radius: 6px;
    padding: 0px;
    font-size: 14px;
    font-weight: 700;
}}
QPushButton#StepperBtn:hover {{
    background-color: {WARM_GREEN_PALETTE["green_soft"]};
}}
QSpinBox#StepperSpin {{
    background-color: transparent;
    border: none;
    padding: 2px 4px;
    font-size: 13px;
    font-weight: 700;
    color: {WARM_GREEN_PALETTE["text"]};
}}
QCheckBox {{
    spacing: 7px;
    font-size: 12px;
}}
QTableWidget {{
    background-color: {WARM_GREEN_PALETTE["card"]};
    alternate-background-color: {WARM_GREEN_PALETTE["card_alt"]};
    border: 1px solid {WARM_GREEN_PALETTE["border"]};
    border-radius: 10px;
    gridline-color: transparent;
    selection-background-color: {WARM_GREEN_PALETTE["green_soft"]};
    selection-color: {WARM_GREEN_PALETTE["text"]};
    font-size: 12px;
}}
QTableWidget::item {{
    padding: 6px 8px;
    border-bottom: 1px solid #F0EAE0;
}}
QHeaderView::section {{
    background-color: {WARM_GREEN_PALETTE["sand"]};
    color: {WARM_GREEN_PALETTE["green_dark"]};
    border: none;
    border-bottom: 1px solid {WARM_GREEN_PALETTE["border"]};
    padding: 8px 10px;
    font-size: 12px;
    font-weight: 700;
}}
QProgressBar {{
    background-color: {WARM_GREEN_PALETTE["sand"]};
    border: 1px solid {WARM_GREEN_PALETTE["border"]};
    border-radius: 7px;
    height: 12px;
    text-align: center;
}}
QProgressBar::chunk {{
    background-color: {WARM_GREEN_PALETTE["green"]};
    border-radius: 6px;
}}
QPlainTextEdit#LogConsole {{
    background-color: {WARM_GREEN_PALETTE["log_bg"]};
    color: {WARM_GREEN_PALETTE["log_fg"]};
    border-radius: 10px;
    padding: 8px;
    font-family: "Consolas", monospace;
    font-size: 11px;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: #CFC5B4;
    border-radius: 5px;
    min-height: 24px;
}}
QScrollBar::handle:vertical:hover {{
    background: #B8AC97;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}
"""


def resolve_asset_path(filename: str) -> Path | None:
    """Resolve an image/icon asset from PyInstaller _MEIPASS or repo assets/."""
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "assets" / filename)
    candidates.append(Path(__file__).resolve().parents[2] / "assets" / filename)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def load_app_icon() -> QIcon:
    """Load the application icon (.ico preferred on Windows, .png elsewhere)."""
    order = ("logo.ico", "logo.png") if sys.platform == "win32" else ("logo.png", "logo.ico")
    for fname in order:
        path = resolve_asset_path(fname)
        if path is not None:
            icon = QIcon(str(path))
            if not icon.isNull():
                return icon
    return QIcon()


def _make_logo_label(size: int) -> QLabel | None:
    logo_path = resolve_asset_path("logo.png")
    if logo_path is None:
        return None
    pixmap = QPixmap(str(logo_path))
    if pixmap.isNull():
        return None
    lbl = QLabel()
    lbl.setPixmap(
        pixmap.scaled(
            size,
            size,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    )
    lbl.setFixedSize(size, size)
    return lbl


def format_duration(seconds: float | None) -> str:
    """Format duration in seconds as H:MM:SS or MM:SS."""
    if seconds is None:
        return "-"
    total = max(0, int(round(seconds)))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def format_telemetry(avg_watts: float | None, avg_hr: float | None) -> str:
    """Format power and heart-rate summary for the rides table."""
    pwr = f"{round(avg_watts)} W" if avg_watts is not None else "- W"
    hr = f"{round(avg_hr)} bpm" if avg_hr is not None else "- bpm"
    return f"{pwr} • {hr}"


def _add_card_shadow(widget: QWidget) -> None:
    shadow = QGraphicsDropShadowEffect(widget)
    shadow.setBlurRadius(18)
    shadow.setOffset(0, 3)
    shadow.setColor(QColor(35, 43, 35, 22))
    widget.setGraphicsEffect(shadow)


def _make_pill_label(text: str, bg: str, fg: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
    lbl.setStyleSheet(
        f"background-color: {bg}; color: {fg}; border-radius: 10px; "
        f"padding: 3px 10px; font-size: 11px; font-weight: 700;"
    )
    return lbl


class _WorkerBridge(QObject):
    """Signals used by background threads to safely update Qt widgets."""

    run_on_ui = Signal(object)
    mfa_requested = Signal(object, object)


class DayStepper(QFrame):
    """Clean rounded [-] [N days] [+] stepper replacing cramped QSpinBox arrows."""

    def __init__(self, *, minimum: int = 1, maximum: int = 365, value: int = 7) -> None:
        super().__init__()
        self.setObjectName("StepperFrame")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 3, 4, 3)
        lay.setSpacing(4)

        self.minus_btn = QPushButton("−")
        self.minus_btn.setObjectName("StepperBtn")
        self.minus_btn.setFixedSize(26, 26)
        self.minus_btn.setCursor(Qt.CursorShape.PointingHandCursor)

        self.spin = QSpinBox()
        self.spin.setObjectName("StepperSpin")
        self.spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.spin.setRange(minimum, maximum)
        self.spin.setValue(value)
        self.spin.setSuffix(" days")
        self.spin.setMinimumWidth(78)

        self.plus_btn = QPushButton("+")
        self.plus_btn.setObjectName("StepperBtn")
        self.plus_btn.setFixedSize(26, 26)
        self.plus_btn.setCursor(Qt.CursorShape.PointingHandCursor)

        self.minus_btn.clicked.connect(self.spin.stepDown)
        self.plus_btn.clicked.connect(self.spin.stepUp)

        lay.addWidget(self.minus_btn)
        lay.addWidget(self.spin)
        lay.addWidget(self.plus_btn)


class StartupSyncDialog(QDialog):
    """Welcome-back popup asking whether to sync rides since last open/sync."""

    def __init__(
        self,
        parent: QWidget,
        *,
        suggested_days: int,
        elapsed_days: int | None,
        reference_iso: str | None,
        device_name: str = "Garmin Device",
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Welcome Back — Sync Recent Rides?")
        self.setModal(True)
        self.setMinimumWidth(470)
        self.auto_upload = False
        self.chosen_days = suggested_days

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(14)

        card = QFrame()
        card.setObjectName("Card")
        _add_card_shadow(card)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(18, 18, 18, 18)
        card_layout.setSpacing(12)

        title_row = QHBoxLayout()
        title_row.setSpacing(10)
        logo_lbl = _make_logo_label(34)
        if logo_lbl is not None:
            title_row.addWidget(logo_lbl)
        title = QLabel("Check for New MyWhoosh Rides?")
        title.setObjectName("CardTitle")
        title.setStyleSheet(f"font-size: 16px; font-weight: 700; color: {WARM_GREEN_PALETTE['green_dark']};")
        title_row.addWidget(title)
        title_row.addStretch()
        card_layout.addLayout(title_row)

        if elapsed_days is not None and reference_iso is not None:
            try:
                ref_local = datetime.fromisoformat(reference_iso).astimezone().strftime("%b %d, %Y %H:%M")
            except ValueError:
                ref_local = reference_iso[:16]
            day_word = "day" if elapsed_days == 1 else "days"
            desc_text = (
                f"It has been {elapsed_days} {day_word} since your last activity check ({ref_local}).\n"
                f"How many days of rides should we pull from MyWhoosh?"
            )
        else:
            desc_text = (
                "Ready to check MyWhoosh for rides that haven't been uploaded to Garmin Connect yet."
            )

        desc = QLabel(desc_text)
        desc.setWordWrap(True)
        desc.setObjectName("MutedLabel")
        card_layout.addWidget(desc)

        days_row = QHBoxLayout()
        days_row.setSpacing(10)
        days_lbl = QLabel("Fetch rides from the last:")
        days_lbl.setStyleSheet("font-weight: 600;")
        days_row.addWidget(days_lbl)

        self.days_stepper = DayStepper(minimum=1, maximum=365, value=suggested_days)
        self.days_spin = self.days_stepper.spin
        days_row.addWidget(self.days_stepper)
        days_row.addStretch()
        card_layout.addLayout(days_row)

        chips_row = QHBoxLayout()
        chips_row.setSpacing(6)
        quick_options = sorted({5, 6, 7, 14, 30, suggested_days})
        for d in quick_options[:5]:
            label = f"{d}d (since sync)" if d == suggested_days and elapsed_days is not None else f"{d} days"
            chip = QPushButton(label)
            chip.setObjectName("ChipButton")
            chip.clicked.connect(lambda _checked=False, val=d: self.days_spin.setValue(val))
            chips_row.addWidget(chip)
        chips_row.addStretch()
        card_layout.addLayout(chips_row)

        self.auto_upload_chk = QCheckBox(
            f"Automatically spoof as {device_name} and upload un-uploaded rides right away"
        )
        card_layout.addWidget(self.auto_upload_chk)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        skip_btn = QPushButton("Skip for Now")
        skip_btn.clicked.connect(self.reject)
        btn_row.addWidget(skip_btn)

        fetch_btn = QPushButton("Fetch Un-uploaded Rides")
        fetch_btn.setObjectName("PrimaryButton")
        fetch_btn.clicked.connect(self._on_accept)
        btn_row.addWidget(fetch_btn)
        card_layout.addLayout(btn_row)

        layout.addWidget(card)

    def _on_accept(self) -> None:
        self.chosen_days = self.days_spin.value()
        self.auto_upload = self.auto_upload_chk.isChecked()
        self.accept()


class UploadSummaryDialog(QDialog):
    """In-app popup summarizing upload/spoof results, file counts, and ride stats."""

    def __init__(
        self,
        parent: QWidget,
        *,
        summary: SyncSummary,
        dry_run: bool,
        staging_dir: Path,
    ) -> None:
        super().__init__(parent)
        self.staging_dir = staging_dir
        self.setWindowTitle("Spoof Complete" if dry_run else "Garmin Upload Summary")
        self.setModal(True)
        self.setMinimumWidth(560)
        self.setMinimumHeight(440)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(12)

        # --- Top Status Banner ---
        status = summary.overall_status
        if status == "success":
            banner_bg = WARM_GREEN_PALETTE["green_soft"]
            banner_fg = WARM_GREEN_PALETTE["green_dark"]
            heading = (
                "Local FIT Spoofing Complete"
                if dry_run
                else "Upload to Garmin Connect Successful"
            )
            sub = f"All processed files rewritten as {summary.spoofed_device_name}."
        elif status == "partial":
            banner_bg = WARM_GREEN_PALETTE["amber_soft"]
            banner_fg = WARM_GREEN_PALETTE["amber_text"]
            heading = "Completed with Some Warnings or Errors"
            sub = f"Spoofed as {summary.spoofed_device_name}; check ride details below."
        elif status == "empty":
            banner_bg = WARM_GREEN_PALETTE["sand"]
            banner_fg = WARM_GREEN_PALETTE["text"]
            heading = "No Rides Processed"
            sub = "Select one or more rides to spoof and upload."
        else:
            banner_bg = WARM_GREEN_PALETTE["red_soft"]
            banner_fg = WARM_GREEN_PALETTE["red_text"]
            heading = "Upload Failed"
            sub = summary.errors[0] if summary.errors else "Could not upload selected rides."

        banner = QFrame()
        banner.setStyleSheet(
            f"background-color: {banner_bg}; border-radius: 12px; border: 1px solid {WARM_GREEN_PALETTE['border']};"
        )
        b_layout = QVBoxLayout(banner)
        b_layout.setContentsMargins(16, 14, 16, 14)
        self.heading_lbl = QLabel(heading)
        self.heading_lbl.setStyleSheet(f"font-size: 16px; font-weight: 700; color: {banner_fg};")
        self.sub_lbl = QLabel(sub)
        self.sub_lbl.setWordWrap(True)
        self.sub_lbl.setStyleSheet(f"font-size: 12px; color: {banner_fg};")
        b_layout.addWidget(self.heading_lbl)
        b_layout.addWidget(self.sub_lbl)
        root.addWidget(banner)

        # --- Stats Grid ---
        stats_grid = QGridLayout()
        stats_grid.setSpacing(10)
        primary_count = summary.dry_run_spoofed if dry_run else summary.uploaded
        primary_label = "Spoofed Locally" if dry_run else "Uploaded"
        tiles = [
            (primary_label, str(primary_count)),
            ("Duplicates", str(summary.duplicates)),
            ("Failed", str(summary.failed)),
            ("Total Distance", f"{summary.total_distance_km:.1f} km"),
            ("Total Time", format_duration(summary.total_duration_seconds)),
        ]
        for col, (label, val) in enumerate(tiles):
            tile = QFrame()
            tile.setObjectName("StatTile")
            t_lay = QVBoxLayout(tile)
            t_lay.setContentsMargins(12, 10, 12, 10)
            t_lay.setSpacing(2)
            v_lbl = QLabel(val)
            v_lbl.setObjectName("StatValue")
            v_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            k_lbl = QLabel(label)
            k_lbl.setObjectName("StatLabel")
            k_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            t_lay.addWidget(v_lbl)
            t_lay.addWidget(k_lbl)
            stats_grid.addWidget(tile, 0, col)
        root.addLayout(stats_grid)

        # --- Per-Ride Breakdown ---
        details_card = QFrame()
        details_card.setObjectName("Card")
        d_lay = QVBoxLayout(details_card)
        d_lay.setContentsMargins(14, 12, 14, 12)
        d_lay.setSpacing(8)
        d_title = QLabel("Processed Rides")
        d_title.setObjectName("CardTitle")
        d_lay.addWidget(d_title)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll_body = QWidget()
        scroll_body.setStyleSheet(f"background-color: {WARM_GREEN_PALETTE['card']};")
        list_lay = QVBoxLayout(scroll_body)
        list_lay.setContentsMargins(0, 0, 4, 0)
        list_lay.setSpacing(8)

        for item in summary.items:
            row = QFrame()
            row.setObjectName("StatTile")
            r_lay = QVBoxLayout(row)
            r_lay.setContentsMargins(12, 8, 12, 8)
            r_lay.setSpacing(4)

            top = QHBoxLayout()
            name_lbl = QLabel(item.title)
            name_lbl.setStyleSheet("font-weight: 700; font-size: 12px;")
            top.addWidget(name_lbl)
            top.addStretch()

            pill_styles = {
                "uploaded": ("Uploaded", WARM_GREEN_PALETTE["green_soft"], WARM_GREEN_PALETTE["green_dark"]),
                "dry_run": ("Spoofed", WARM_GREEN_PALETTE["green_soft"], WARM_GREEN_PALETTE["green_dark"]),
                "duplicate": ("Duplicate", WARM_GREEN_PALETTE["amber_soft"], WARM_GREEN_PALETTE["amber_text"]),
                "failed": ("Failed", WARM_GREEN_PALETTE["red_soft"], WARM_GREEN_PALETTE["red_text"]),
            }
            p_text, p_bg, p_fg = pill_styles[item.outcome]
            top.addWidget(_make_pill_label(p_text, p_bg, p_fg))
            r_lay.addLayout(top)

            dist_str = f"{item.distance_km:.1f} km" if item.distance_km is not None else "- km"
            meta_parts = [
                dist_str,
                format_duration(item.duration_seconds),
                format_telemetry(item.avg_power_watts, item.avg_heart_rate_bpm),
            ]
            if item.garmin_activity_id:
                meta_parts.append(f"Garmin ID: {item.garmin_activity_id}")
            meta_lbl = QLabel("  •  ".join(meta_parts))
            meta_lbl.setObjectName("MutedLabel")
            r_lay.addWidget(meta_lbl)

            if item.error_message:
                err_lbl = QLabel(f"Error: {item.error_message}")
                err_lbl.setWordWrap(True)
                err_lbl.setStyleSheet(f"color: {WARM_GREEN_PALETTE['red_text']}; font-size: 11px;")
                r_lay.addWidget(err_lbl)
            for warn in item.warnings:
                w_lbl = QLabel(f"Note: {warn}")
                w_lbl.setWordWrap(True)
                w_lbl.setStyleSheet(f"color: {WARM_GREEN_PALETTE['amber_text']}; font-size: 11px;")
                r_lay.addWidget(w_lbl)

            list_lay.addWidget(row)

        list_lay.addStretch()
        scroll.setWidget(scroll_body)
        d_lay.addWidget(scroll)
        root.addWidget(details_card, stretch=1)

        # --- Footer Buttons ---
        footer = QHBoxLayout()
        open_gc_btn = QPushButton("Open Garmin Connect")
        open_gc_btn.clicked.connect(lambda: webbrowser.open(GARMIN_ACTIVITIES_URL))
        footer.addWidget(open_gc_btn)

        open_dir_btn = QPushButton("Open Staging Folder")
        open_dir_btn.clicked.connect(lambda: _open_folder(self.staging_dir))
        footer.addWidget(open_dir_btn)

        footer.addStretch()
        done_btn = QPushButton("Done")
        done_btn.setObjectName("PrimaryButton")
        done_btn.clicked.connect(self.accept)
        footer.addWidget(done_btn)
        root.addLayout(footer)


def _open_folder(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        os.startfile(path)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


class MainWindow(QMainWindow):
    """Main desktop application window."""

    def __init__(
        self,
        *,
        paths: AppPaths | None = None,
        show_startup_prompt: bool = True,
    ) -> None:
        super().__init__()
        self.paths = paths or AppPaths.from_home()
        self.paths.ensure_dirs()
        self.config_data = load_config(self.paths)
        self.state_store = StateStore(self.paths.db_file)
        self._show_startup_prompt = show_startup_prompt

        self._candidates: list[RideCandidate] = []
        self._selected_ids: set[str] = set()
        self._busy = False

        self._bridge = _WorkerBridge()
        self._bridge.run_on_ui.connect(lambda fn: fn())
        self._bridge.mfa_requested.connect(self._handle_mfa_request)

        self.setWindowTitle("MyWhoosh -> Garmin Connect")
        icon = load_app_icon()
        if not icon.isNull():
            self.setWindowIcon(icon)
        self.resize(1040, 760)
        self.setMinimumSize(880, 620)
        self._build_ui()
        self._update_session_badges()
        self._log(f"Ready. Spoofed FIT staging folder: {self.paths.spoofed_staging_dir}")

        if self._show_startup_prompt:
            QTimer.singleShot(250, self._maybe_show_startup_prompt)

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(18, 18, 18, 18)
        outer.setSpacing(14)

        # --- Hero Banner ---
        hero = QFrame()
        hero.setObjectName("HeroBanner")
        _add_card_shadow(hero)
        h_lay = QHBoxLayout(hero)
        h_lay.setContentsMargins(20, 16, 20, 16)
        h_lay.setSpacing(14)

        hero_logo = _make_logo_label(46)
        if hero_logo is not None:
            h_lay.addWidget(hero_logo)

        title_col = QVBoxLayout()
        title_col.setSpacing(3)
        title_lbl = QLabel("MyWhoosh -> Garmin Connect")
        title_lbl.setObjectName("HeroTitle")
        sub_lbl = QLabel("Harvest un-uploaded rides, spoof Garmin device metadata, and upload in seconds")
        sub_lbl.setObjectName("HeroSubtitle")
        title_col.addWidget(title_lbl)
        title_col.addWidget(sub_lbl)
        h_lay.addLayout(title_col)
        h_lay.addStretch()

        self.mw_badge = _make_pill_label("MyWhoosh: Checking", "#E3F0E5", "#1E4C2B")
        self.gc_badge = _make_pill_label("Garmin: Checking", "#E3F0E5", "#1E4C2B")
        h_lay.addWidget(self.mw_badge)
        h_lay.addWidget(self.gc_badge)

        self.settings_toggle_btn = QPushButton("Accounts & Settings")
        self.settings_toggle_btn.setObjectName("HeaderPillButton")
        self.settings_toggle_btn.setCheckable(True)
        self.settings_toggle_btn.clicked.connect(self._toggle_accounts_drawer)
        h_lay.addWidget(self.settings_toggle_btn)
        outer.addWidget(hero)

        # --- Collapsible Accounts & Device Drawer ---
        self.accounts_card = QFrame()
        self.accounts_card.setObjectName("Card")
        _add_card_shadow(self.accounts_card)
        ac_lay = QGridLayout(self.accounts_card)
        ac_lay.setContentsMargins(18, 16, 18, 16)
        ac_lay.setHorizontalSpacing(12)
        ac_lay.setVerticalSpacing(10)
        ac_lay.setColumnStretch(1, 1)
        ac_lay.setColumnStretch(3, 1)

        ac_title = QLabel("Accounts & Garmin Device Profile")
        ac_title.setObjectName("CardTitle")
        ac_lay.addWidget(ac_title, 0, 0, 1, 5)

        ac_lay.addWidget(QLabel("MyWhoosh Email"), 1, 0)
        self.mw_email_edit = QLineEdit(self.config_data.mywhoosh_email)
        self.mw_email_edit.setPlaceholderText("you@example.com")
        ac_lay.addWidget(self.mw_email_edit, 1, 1)

        ac_lay.addWidget(QLabel("MyWhoosh Password"), 1, 2)
        self.mw_pass_edit = QLineEdit(get_secret(KEYRING_MYWHOOSH_USER, "MW2GC_MYWHOOSH_PASSWORD") or "")
        self.mw_pass_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.mw_pass_edit.setPlaceholderText("Stored in Windows Credential Manager")
        ac_lay.addWidget(self.mw_pass_edit, 1, 3)

        self.mw_auth_btn = QPushButton("Login MyWhoosh")
        self.mw_auth_btn.clicked.connect(self._on_auth_mywhoosh)
        ac_lay.addWidget(self.mw_auth_btn, 1, 4)

        ac_lay.addWidget(QLabel("Garmin Email"), 2, 0)
        self.gc_email_edit = QLineEdit(self.config_data.garmin_email)
        self.gc_email_edit.setPlaceholderText("you@example.com")
        ac_lay.addWidget(self.gc_email_edit, 2, 1)

        ac_lay.addWidget(QLabel("Garmin Password"), 2, 2)
        self.gc_pass_edit = QLineEdit(get_secret(KEYRING_GARMIN_USER, "MW2GC_GARMIN_PASSWORD") or "")
        self.gc_pass_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.gc_pass_edit.setPlaceholderText("Stored in Windows Credential Manager")
        ac_lay.addWidget(self.gc_pass_edit, 2, 3)

        self.gc_auth_btn = QPushButton("Login Garmin")
        self.gc_auth_btn.clicked.connect(self._on_auth_garmin)
        ac_lay.addWidget(self.gc_auth_btn, 2, 4)

        dev_row = QHBoxLayout()
        dev_row.setSpacing(10)
        dev_row.addWidget(QLabel("Spoof As:"))
        self.preset_combo = QComboBox()
        self.preset_combo.addItems(list(PRESET_LABELS.values()))
        current_label = PRESET_LABELS.get(self.config_data.device_preset, PRESET_LABELS["edge_1040"])
        self.preset_combo.setCurrentText(current_label)
        self.preset_combo.setMinimumWidth(240)
        self.preset_combo.currentTextChanged.connect(self._on_preset_changed)
        dev_row.addWidget(self.preset_combo)

        self.custom_id_lbl = QLabel("Product ID:")
        self.custom_id_edit = QLineEdit(str(self.config_data.custom_product_id))
        self.custom_id_edit.setMaximumWidth(80)
        self.custom_id_edit.setPlaceholderText("e.g. 3224")
        dev_row.addWidget(self.custom_id_lbl)
        dev_row.addWidget(self.custom_id_edit)
        is_custom = self.config_data.device_preset == "custom"
        self.custom_id_lbl.setVisible(is_custom)
        self.custom_id_edit.setVisible(is_custom)

        dev_row.addWidget(QLabel("Unit ID:"))
        self.serial_edit = QLineEdit(str(self.config_data.serial_number))
        self.serial_edit.setMaximumWidth(130)
        dev_row.addWidget(self.serial_edit)
        dev_row.addStretch()

        self.save_btn = QPushButton("Save Settings")
        self.save_btn.clicked.connect(self._on_save_settings)
        dev_row.addWidget(self.save_btn)
        ac_lay.addLayout(dev_row, 3, 0, 1, 5)

        outer.addWidget(self.accounts_card)
        needs_setup = not (
            self.paths.mywhoosh_session_file.is_file()
            and self.paths.garmin_token_file.is_file()
        )
        self.accounts_card.setVisible(needs_setup)
        self.settings_toggle_btn.setChecked(needs_setup)

        # --- Rides Card ---
        rides_card = QFrame()
        rides_card.setObjectName("Card")
        _add_card_shadow(rides_card)
        rc_lay = QVBoxLayout(rides_card)
        rc_lay.setContentsMargins(18, 16, 18, 16)
        rc_lay.setSpacing(12)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(10)

        self.fetch_btn = QPushButton("Fetch Un-uploaded Rides")
        self.fetch_btn.setObjectName("PrimaryButton")
        self.fetch_btn.clicked.connect(lambda: self._start_fetch_rides(self.lookback_spin.value()))
        toolbar.addWidget(self.fetch_btn)

        self.lookback_stepper = DayStepper(
            minimum=1,
            maximum=365,
            value=self.config_data.lookback_days,
        )
        self.lookback_spin = self.lookback_stepper.spin
        toolbar.addWidget(self.lookback_stepper)

        self.show_uploaded_chk = QCheckBox("Show rides already on Garmin")
        self.show_uploaded_chk.toggled.connect(self._refresh_table)
        toolbar.addWidget(self.show_uploaded_chk)

        self.select_all_btn = QPushButton("Select All")
        self.select_all_btn.clicked.connect(self._on_select_all)
        toolbar.addWidget(self.select_all_btn)

        self.select_none_btn = QPushButton("Select None")
        self.select_none_btn.clicked.connect(self._on_select_none)
        toolbar.addWidget(self.select_none_btn)

        toolbar.addStretch()
        self.summary_lbl = QLabel("Click 'Fetch Un-uploaded Rides' to load recent rides")
        self.summary_lbl.setObjectName("MutedLabel")
        toolbar.addWidget(self.summary_lbl)
        rc_lay.addLayout(toolbar)

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ["Pick", "Date & Time", "Ride Title", "Distance", "Duration", "Avg Power / HR", "Status"]
        )
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(42)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 52)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(6, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(6, 150)

        self.table.cellClicked.connect(self._on_table_cell_clicked)
        rc_lay.addWidget(self.table, stretch=1)
        outer.addWidget(rides_card, stretch=1)

        # --- Bottom Action Card ---
        footer_card = QFrame()
        footer_card.setObjectName("Card")
        _add_card_shadow(footer_card)
        fc_lay = QVBoxLayout(footer_card)
        fc_lay.setContentsMargins(18, 14, 18, 14)
        fc_lay.setSpacing(10)

        action_row = QHBoxLayout()
        action_row.setSpacing(10)

        self.upload_btn = QPushButton("Spoof & Upload Selected to Garmin")
        self.upload_btn.setObjectName("PrimaryButton")
        self.upload_btn.clicked.connect(lambda: self._on_process_selected(dry_run=False))
        action_row.addWidget(self.upload_btn)

        self.spoof_only_btn = QPushButton("Spoof Only (Save Locally)")
        self.spoof_only_btn.clicked.connect(lambda: self._on_process_selected(dry_run=True))
        action_row.addWidget(self.spoof_only_btn)

        self.open_folder_btn = QPushButton("Open Staging Folder")
        self.open_folder_btn.clicked.connect(lambda: _open_folder(self.paths.spoofed_staging_dir))
        action_row.addWidget(self.open_folder_btn)

        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setMinimumWidth(180)
        self.progress.setValue(0)
        action_row.addWidget(self.progress, stretch=1)

        self.log_toggle_btn = QPushButton("Activity Log")
        self.log_toggle_btn.setCheckable(True)
        self.log_toggle_btn.setChecked(False)
        self.log_toggle_btn.clicked.connect(self._toggle_log_drawer)
        action_row.addWidget(self.log_toggle_btn)

        fc_lay.addLayout(action_row)

        self.log_console = QPlainTextEdit()
        self.log_console.setObjectName("LogConsole")
        self.log_console.setReadOnly(True)
        self.log_console.setFixedHeight(120)
        self.log_console.setVisible(False)
        fc_lay.addWidget(self.log_console)

        outer.addWidget(footer_card)

    def _toggle_accounts_drawer(self, checked: bool) -> None:
        self.accounts_card.setVisible(checked)

    def _toggle_log_drawer(self, checked: bool) -> None:
        self.log_console.setVisible(checked)

    def _on_preset_changed(self, text: str) -> None:
        is_custom = LABEL_TO_PRESET.get(text) == "custom"
        self.custom_id_lbl.setVisible(is_custom)
        self.custom_id_edit.setVisible(is_custom)

    def _update_session_badges(self) -> None:
        if self.paths.mywhoosh_session_file.is_file():
            self.mw_badge.setText("MyWhoosh: Connected")
            self.mw_badge.setStyleSheet(
                f"background-color: {WARM_GREEN_PALETTE['green_soft']}; "
                f"color: {WARM_GREEN_PALETTE['green_dark']}; "
                "border-radius: 11px; padding: 4px 11px; font-size: 11px; font-weight: 700;"
            )
        else:
            self.mw_badge.setText("MyWhoosh: Login Needed")
            self.mw_badge.setStyleSheet(
                f"background-color: {WARM_GREEN_PALETTE['amber_soft']}; "
                f"color: {WARM_GREEN_PALETTE['amber_text']}; "
                "border-radius: 11px; padding: 4px 11px; font-size: 11px; font-weight: 700;"
            )

        if self.paths.garmin_token_file.is_file():
            self.gc_badge.setText("Garmin: Connected")
            self.gc_badge.setStyleSheet(
                f"background-color: {WARM_GREEN_PALETTE['green_soft']}; "
                f"color: {WARM_GREEN_PALETTE['green_dark']}; "
                "border-radius: 11px; padding: 4px 11px; font-size: 11px; font-weight: 700;"
            )
        else:
            self.gc_badge.setText("Garmin: Login Needed")
            self.gc_badge.setStyleSheet(
                f"background-color: {WARM_GREEN_PALETTE['amber_soft']}; "
                f"color: {WARM_GREEN_PALETTE['amber_text']}; "
                "border-radius: 11px; padding: 4px 11px; font-size: 11px; font-weight: 700;"
            )

    def _log(self, message: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        self.log_console.appendPlainText(f"[{stamp}] {message}")

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        for btn in (
            self.mw_auth_btn,
            self.gc_auth_btn,
            self.save_btn,
            self.fetch_btn,
            self.select_all_btn,
            self.select_none_btn,
            self.upload_btn,
            self.spoof_only_btn,
        ):
            btn.setEnabled(not busy)

    def _run_bg(self, worker: Callable[[], None]) -> None:
        if self._busy:
            return
        self._set_busy(True)
        threading.Thread(target=worker, daemon=True).start()

    def _maybe_show_startup_prompt(self) -> None:
        suggested, elapsed, ref_iso = self.state_store.compute_suggested_lookback_days(
            self.config_data.lookback_days
        )
        self.state_store.record_last_opened()
        if not self.paths.mywhoosh_session_file.is_file():
            return

        dlg = StartupSyncDialog(
            self,
            suggested_days=suggested,
            elapsed_days=elapsed,
            reference_iso=ref_iso,
            device_name=self.config_data.build_device_profile().display_name,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.lookback_spin.setValue(dlg.chosen_days)
            self._start_fetch_rides(dlg.chosen_days, auto_upload=dlg.auto_upload)

    def _save_form_to_config(self) -> AppConfig | None:
        preset_key = LABEL_TO_PRESET.get(self.preset_combo.currentText(), "edge_1040")
        if preset_key not in DEVICE_PRESETS:
            preset_key = "edge_1040"
        custom_pid = self.config_data.custom_product_id
        if preset_key == "custom":
            try:
                custom_pid = int(self.custom_id_edit.text().strip())
                if not (1 <= custom_pid <= 65535):
                    raise ValueError
            except ValueError:
                QMessageBox.warning(
                    self,
                    "Invalid Product ID",
                    "Custom Garmin Product ID must be an integer between 1 and 65535.",
                )
                return None
        raw_serial = self.serial_edit.text().strip()
        try:
            serial_val = int(raw_serial) if raw_serial else generate_synthetic_unit_id()
        except ValueError:
            QMessageBox.warning(self, "Invalid Unit ID", "Unit ID / Serial Number must be an integer.")
            return None

        cfg = AppConfig(
            mywhoosh_email=self.mw_email_edit.text().strip(),
            mywhoosh_device_name=self.config_data.mywhoosh_device_name,
            garmin_email=self.gc_email_edit.text().strip(),
            device_preset=preset_key,
            custom_product_id=custom_pid,
            custom_device_name=(
                f"Custom Garmin ({custom_pid})"
                if preset_key == "custom"
                else self.config_data.custom_device_name
            ),
            serial_number=serial_val,
            lookback_days=self.lookback_spin.value(),
            poll_interval_minutes=self.config_data.poll_interval_minutes,
            keep_staged_files=True,
            notify_on_sync=False,
        )
        save_config(cfg, self.paths)
        self.config_data = cfg
        if self.mw_pass_edit.text():
            store_secret(KEYRING_MYWHOOSH_USER, self.mw_pass_edit.text())
        if self.gc_pass_edit.text():
            store_secret(KEYRING_GARMIN_USER, self.gc_pass_edit.text())
        return cfg

    def _on_save_settings(self) -> None:
        cfg = self._save_form_to_config()
        if cfg is not None:
            profile = cfg.build_device_profile()
            self._log(
                f"Saved settings ({profile.display_name}, product={profile.product}, serial={cfg.serial_number}, lookback={cfg.lookback_days}d)."
            )
            QMessageBox.information(
                self,
                "Settings Saved",
                f"Credentials and {profile.display_name} settings saved.",
            )

    def _handle_mfa_request(self, done_event: object, holder: object) -> None:
        code, ok = QInputDialog.getText(
            self,
            "Garmin MFA Required",
            "Enter your Garmin verification / MFA code:",
        )
        if isinstance(holder, dict):
            holder["code"] = code.strip() if ok else ""
        if isinstance(done_event, threading.Event):
            done_event.set()

    def _prompt_mfa_from_worker(self) -> str:
        done = threading.Event()
        holder: dict[str, str] = {"code": ""}
        self._bridge.mfa_requested.emit(done, holder)
        done.wait()
        return holder["code"]

    def _on_auth_mywhoosh(self) -> None:
        cfg = self._save_form_to_config()
        if cfg is None:
            return
        email = cfg.mywhoosh_email
        password = self.mw_pass_edit.text()
        if not email or not password:
            QMessageBox.warning(self, "Missing Credentials", "Enter your MyWhoosh email and password first.")
            return

        self._log("Signing in to MyWhoosh...")

        def worker() -> None:
            try:
                harvester = CloudMyWhooshHarvester(
                    session_file=self.paths.mywhoosh_session_file,
                    username=email,
                    password=password,
                    device_name=cfg.mywhoosh_device_name,
                )
                harvester.authenticate_interactive(email, password)

                def ok() -> None:
                    self._update_session_badges()
                    self._log("MyWhoosh login succeeded.")
                    self._set_busy(False)
                    QMessageBox.information(self, "MyWhoosh Connected", "MyWhoosh session saved successfully.")

                self._bridge.run_on_ui.emit(ok)
            except MyWhooshHarvesterError as exc:
                msg = str(exc)

                def err() -> None:
                    self._update_session_badges()
                    self._log(f"MyWhoosh login error: {msg}")
                    self._set_busy(False)
                    QMessageBox.warning(self, "MyWhoosh Login", msg)

                self._bridge.run_on_ui.emit(err)

        self._run_bg(worker)

    def _on_auth_garmin(self) -> None:
        cfg = self._save_form_to_config()
        if cfg is None:
            return
        email = cfg.garmin_email
        password = self.gc_pass_edit.text()
        if not email or not password:
            QMessageBox.warning(self, "Missing Credentials", "Enter your Garmin email and password first.")
            return

        self._log("Signing in to Garmin Connect...")

        def worker() -> None:
            try:
                uploader = GarminConnectUploader(self.paths.garmin_token_file)
                uploader.authenticate_interactive(
                    email=email,
                    password=password,
                    mfa_provider=self._prompt_mfa_from_worker,
                )
                self.state_store.set_garmin_auth_block(None)
                name = uploader.verify_session()

                def ok() -> None:
                    self._update_session_badges()
                    self._log(f"Garmin Connect login succeeded ({name}).")
                    self._set_busy(False)
                    QMessageBox.information(
                        self,
                        "Garmin Connected",
                        f"Signed in to Garmin Connect ({name}) and cached tokens.",
                    )

                self._bridge.run_on_ui.emit(ok)
            except GarminUploaderError as exc:
                msg = str(exc)

                def err() -> None:
                    self._update_session_badges()
                    self._log(f"Garmin login error: {msg}")
                    self._set_busy(False)
                    QMessageBox.critical(self, "Garmin Login", msg)

                self._bridge.run_on_ui.emit(err)

        self._run_bg(worker)

    def _build_sync_service(self, cfg: AppConfig) -> SyncService:
        harvester = CloudMyWhooshHarvester(
            session_file=self.paths.mywhoosh_session_file,
            username=cfg.mywhoosh_email or None,
            password=self.mw_pass_edit.text() or get_secret(KEYRING_MYWHOOSH_USER, "MW2GC_MYWHOOSH_PASSWORD"),
            device_name=cfg.mywhoosh_device_name,
        )
        uploader = GarminConnectUploader(self.paths.garmin_token_file)
        return SyncService(
            config=cfg,
            paths=self.paths,
            state_store=self.state_store,
            harvester=harvester,
            uploader=uploader,
        )

    def _start_fetch_rides(self, lookback_days: int, *, auto_upload: bool = False) -> None:
        cfg = self._save_form_to_config()
        if cfg is None:
            return
        self._log(f"Fetching MyWhoosh rides from the last {lookback_days} day(s)...")
        self.progress.setRange(0, 0)

        def worker() -> None:
            try:
                service = self._build_sync_service(cfg)
                candidates, garmin_warning = service.fetch_ride_candidates(
                    lookback_days=lookback_days,
                    check_garmin=True,
                )

                def done() -> None:
                    self.progress.setRange(0, 100)
                    self.progress.setValue(0)
                    self._candidates = candidates
                    self._selected_ids = {
                        c.activity.activity_id for c in candidates if c.needs_upload
                    }
                    self._refresh_table()
                    pending_count = sum(1 for c in candidates if c.needs_upload)
                    self._log(f"Fetched {len(candidates)} ride(s); {pending_count} not yet on Garmin.")
                    if garmin_warning:
                        self._log(f"Warning: {garmin_warning}")
                    self._update_session_badges()
                    self._set_busy(False)
                    if auto_upload and self._selected_ids:
                        self._on_process_selected(dry_run=False)

                self._bridge.run_on_ui.emit(done)
            except MyWhooshHarvesterError as exc:
                msg = str(exc)

                def err() -> None:
                    self.progress.setRange(0, 100)
                    self.progress.setValue(0)
                    self._log(f"Fetch failed: {msg}")
                    self._set_busy(False)
                    QMessageBox.warning(self, "Fetch Rides Failed", msg)

                self._bridge.run_on_ui.emit(err)

        self._run_bg(worker)

    def _visible_candidates(self) -> list[RideCandidate]:
        show_all = self.show_uploaded_chk.isChecked()
        return [c for c in self._candidates if show_all or c.needs_upload]

    def _refresh_table(self) -> None:
        visible = self._visible_candidates()
        self.table.setRowCount(len(visible))

        for row_idx, c in enumerate(visible):
            act = c.activity
            aid = act.activity_id
            checked = aid in self._selected_ids

            pick_item = QTableWidgetItem("✓" if checked else "")
            pick_item.setData(Qt.ItemDataRole.UserRole, aid)
            pick_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            pick_item.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold))
            self.table.setItem(row_idx, 0, pick_item)

            local_dt = act.started_at.astimezone().strftime("%b %d, %Y  %H:%M")
            dt_item = QTableWidgetItem(local_dt)
            dt_item.setData(Qt.ItemDataRole.UserRole, aid)
            self.table.setItem(row_idx, 1, dt_item)

            title_item = QTableWidgetItem(act.title)
            title_item.setFont(QFont("Segoe UI", 10, QFont.Weight.DemiBold))
            self.table.setItem(row_idx, 2, title_item)

            dist_str = f"{act.distance_km:.1f} km" if act.distance_km is not None else "-"
            dist_item = QTableWidgetItem(dist_str)
            dist_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.table.setItem(row_idx, 3, dist_item)

            dur_item = QTableWidgetItem(format_duration(act.duration_seconds))
            dur_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.table.setItem(row_idx, 4, dur_item)

            telem_item = QTableWidgetItem(format_telemetry(act.avg_power_watts, act.avg_heart_rate_bpm))
            telem_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.setItem(row_idx, 5, telem_item)

            status_lbl = self._make_status_pill(c.display_status)
            pill_wrap = QWidget()
            pw_lay = QHBoxLayout(pill_wrap)
            pw_lay.setContentsMargins(6, 5, 6, 5)
            pw_lay.addWidget(status_lbl)
            self.table.setCellWidget(row_idx, 6, pill_wrap)

        selected_count = sum(1 for c in visible if c.activity.activity_id in self._selected_ids)
        if not self._candidates:
            self.summary_lbl.setText("Click 'Fetch Un-uploaded Rides' to load recent rides")
        elif not visible:
            self.summary_lbl.setText("All caught up! Every recent ride is already on Garmin.")
        else:
            self.summary_lbl.setText(f"Showing {len(visible)} ride(s) • {selected_count} selected")

    def _make_status_pill(self, status_text: str) -> QLabel:
        if status_text in ("Uploaded", "Already on Garmin", "Spoofed (Local)"):
            return _make_pill_label(
                status_text,
                WARM_GREEN_PALETTE["green_soft"],
                WARM_GREEN_PALETTE["green_dark"],
            )
        if status_text in ("Failed (Retry)",):
            return _make_pill_label(
                status_text,
                WARM_GREEN_PALETTE["red_soft"],
                WARM_GREEN_PALETTE["red_text"],
            )
        return _make_pill_label(
            status_text,
            WARM_GREEN_PALETTE["amber_soft"],
            WARM_GREEN_PALETTE["amber_text"],
        )

    def _on_table_cell_clicked(self, row: int, _col: int) -> None:
        item = self.table.item(row, 0)
        if item is None:
            return
        aid = item.data(Qt.ItemDataRole.UserRole)
        if aid:
            self._toggle_row_id(str(aid))

    def _toggle_row_id(self, activity_id: str) -> None:
        if activity_id in self._selected_ids:
            self._selected_ids.remove(activity_id)
        else:
            self._selected_ids.add(activity_id)
        self._refresh_table()

    def _on_select_all(self) -> None:
        for c in self._visible_candidates():
            self._selected_ids.add(c.activity.activity_id)
        self._refresh_table()

    def _on_select_none(self) -> None:
        self._selected_ids.clear()
        self._refresh_table()

    def _on_process_selected(self, *, dry_run: bool) -> None:
        cfg = self._save_form_to_config()
        if cfg is None:
            return
        chosen = [
            c.activity for c in self._candidates if c.activity.activity_id in self._selected_ids
        ]
        if not chosen:
            QMessageBox.information(self, "No Rides Selected", "Pick at least one ride to process.")
            return

        mode_label = "Spoofing locally" if dry_run else "Spoofing & uploading to Garmin"
        self._log(f"{mode_label} for {len(chosen)} ride(s) as {cfg.build_device_profile().display_name}...")
        self.progress.setRange(0, len(chosen))
        self.progress.setValue(0)

        def worker() -> None:
            service = self._build_sync_service(cfg)

            def on_progress(idx: int, total: int, act, outcome: str) -> None:
                def update() -> None:
                    if outcome == "starting":
                        self._log(f"[{idx}/{total}] Processing '{act.title}'...")
                    else:
                        self.progress.setValue(idx)
                        self._log(f"[{idx}/{total}] '{act.title}' -> {outcome}")

                self._bridge.run_on_ui.emit(update)

            try:
                summary = service.process_selected_rides(
                    chosen,
                    dry_run=dry_run,
                    progress_callback=on_progress,
                )
                refreshed, _ = service.fetch_ride_candidates(
                    lookback_days=cfg.lookback_days,
                    check_garmin=not dry_run,
                )
            except SyncLockError as exc:
                msg = str(exc)

                def locked() -> None:
                    self._log(msg)
                    self._set_busy(False)
                    QMessageBox.warning(self, "Sync In Progress", msg)

                self._bridge.run_on_ui.emit(locked)
                return

            def done() -> None:
                self._candidates = refreshed
                self._selected_ids = {
                    c.activity.activity_id for c in refreshed if c.needs_upload
                }
                self._refresh_table()
                for warn in summary.warnings:
                    self._log(f"Warning: {warn}")
                for err in summary.errors:
                    self._log(f"Error: {err}")
                self._set_busy(False)

                popup = UploadSummaryDialog(
                    self,
                    summary=summary,
                    dry_run=dry_run,
                    staging_dir=self.paths.spoofed_staging_dir,
                )
                popup.exec()

            self._bridge.run_on_ui.emit(done)

        self._run_bg(worker)


def launch_gui(home: Path | None = None) -> None:
    """Launch the PySide6 desktop GUI."""
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("mw2gc.MyWhoosh2Garmin.App")
        except Exception:
            pass
    app = QApplication.instance() or QApplication(sys.argv)
    icon = load_app_icon()
    if not icon.isNull():
        app.setWindowIcon(icon)
    app.setStyleSheet(WARM_GREEN_QSS)
    window = MainWindow(paths=AppPaths.from_home(home), show_startup_prompt=True)
    window.show()
    app.exec()


if __name__ == "__main__":
    launch_gui()
