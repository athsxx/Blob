"""
Enterprise Light & Dark Theme System, Vector Icon Library, Godrej SVG Logo,
and Isometric 6-Face Optical Cell Face Map for PyQt6.

Matches the locked visual specification in layout.md:
- Matte Visual Studio / Zeiss / .NET neutral surfaces with 1px hairline splitters
- Official Godrej SVG logo (assets/godrej-logo.svg)
- Restrained Godrej Purple selection & primary CTA accent (#810055 Light / #9A2E72 Dark)
- Zero emojis: 100% crisp monochrome SVG icons rendered via QSvgRenderer
"""
from __future__ import annotations

import os
import sys
from typing import Dict, Iterable, Optional, Set

from PyQt6.QtCore import QByteArray, QRectF, QSize, Qt
from PyQt6.QtGui import QIcon, QPainter, QPixmap
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtSvgWidgets import QSvgWidget


# Option A — 90 / 8 / 2 Minimalist Metrology Palette (16 Core Tokens)
# Warm Stone Paper (Light) & Matte Graphite (Dark) + Restrained Godrej Plum
def _expand_palette(core: Dict[str, str], *, brand_logo: str, scrim: str) -> Dict[str, str]:
    """Map the 16 canonical tokens to both canonical and legacy alias keys."""
    return {
        # 16 canonical tokens
        **core,
        # Semantic & legacy aliases (zero KeyErrors across existing callers)
        "main": core["bg_base"],
        "pane": core["bg_subtle"],
        "chrome": core["bg_chrome"],
        "stepper": core["bg_subtle"],
        "footer": core["bg_subtle"],
        "row_hover": core["bg_subtle"],
        "row_selected": core["surface_selected"],
        "row_selected_border": core["accent"],
        "control_bg": core["bg_base"],
        "control_hover": core["bg_subtle"],
        "border_subtle": core["border"],
        "control_border": core["border"],
        "ink": core["text_primary"],
        "ink_secondary": core["text_secondary"],
        "ink_muted": core["text_muted"],
        "brand_logo": brand_logo,
        "accent_fg": "#FFFFFF",
        "pass": core["signal_pass"],
        "pass_bg": core["bg_subtle"],
        "pass_border": core["border"],
        "warn": core["signal_warn"],
        "warn_bg": core["bg_subtle"],
        "warn_border": core["border"],
        "warn_ink": core["text_primary"],
        "fail": core["signal_fail"],
        "fail_bg": core["bg_subtle"],
        "fail_border": core["border"],
        "laser_input": core["signal_info"],
        "laser_input_bg": core["bg_subtle"],
        "laser_output": core["signal_warn"],
        "laser_output_bg": core["bg_subtle"],
        "cad_top": core["bg_base"],
        "cad_left": core["bg_subtle"],
        "cad_right": core["bg_chrome"],
        "cad_stroke": core["text_secondary"],
        "cad_hidden": core["text_muted"],
        "cad_bore": core["border"],
        "cad_ray": core["text_muted"],
        "cad_node_bg": core["bg_base"],
        "cad_node_warn_bg": core["bg_base"],
        "camera_bg": core["bg_stage"],
        "overlay_scrim": scrim,
    }


LIGHT_TOKENS: Dict[str, str] = _expand_palette(
    {
        "bg_base": "#FAFAF9",
        "bg_subtle": "#F2F2EF",
        "bg_chrome": "#EAEAE6",
        "bg_stage": "#181A1F",
        "border": "#DCDCD7",
        "border_strong": "#B8B8B0",
        "text_primary": "#18181B",
        "text_secondary": "#52525B",
        "text_muted": "#8A8A93",
        "surface_selected": "#ECECE8",
        "accent": "#7A1F57",
        "accent_hover": "#631746",
        "signal_pass": "#2E6F4E",
        "signal_warn": "#9A6B26",
        "signal_fail": "#A63A3A",
        "signal_info": "#2F6690",
    },
    brand_logo="#7A1F57",
    scrim="rgba(24, 26, 31, 115)",
)

DARK_TOKENS: Dict[str, str] = _expand_palette(
    {
        "bg_base": "#16171A",
        "bg_subtle": "#1D1F23",
        "bg_chrome": "#121316",
        "bg_stage": "#121418",
        "border": "#2C2F36",
        "border_strong": "#434752",
        "text_primary": "#ECEEF2",
        "text_secondary": "#9CA3AF",
        "text_muted": "#636975",
        "surface_selected": "#25282E",
        "accent": "#9D4478",
        "accent_hover": "#AF558A",
        "signal_pass": "#4EA879",
        "signal_warn": "#C79A4B",
        "signal_fail": "#C86464",
        "signal_info": "#6BA3CC",
    },
    brand_logo="#ECEEF2",
    scrim="rgba(10, 11, 14, 165)",
)

_CURRENT_THEME: str = "light"


def normalize_theme(theme: Optional[str]) -> str:
    return "dark" if str(theme or "").strip().lower() == "dark" else "light"


def get_theme() -> str:
    return _CURRENT_THEME


def set_theme(theme: str) -> str:
    global _CURRENT_THEME
    _CURRENT_THEME = normalize_theme(theme)
    return _CURRENT_THEME


def theme_tokens(theme: Optional[str] = None) -> Dict[str, str]:
    t = normalize_theme(theme or _CURRENT_THEME)
    return DARK_TOKENS if t == "dark" else LIGHT_TOKENS


def build_stylesheet(theme: Optional[str] = None) -> str:
    """Build complete PyQt6 QSS for Light or Dark enterprise desktop mode."""
    c = theme_tokens(theme)
    return f"""
/* ── Base Desktop Application ── */
QMainWindow, QDialog {{
    background-color: {c["main"]};
    color: {c["ink"]};
    font-family: 'Segoe UI', -apple-system, BlinkMacSystemFont, sans-serif;
    font-size: 13px;
}}
QWidget {{
    color: {c["ink"]};
    font-family: 'Segoe UI', -apple-system, BlinkMacSystemFont, sans-serif;
    font-size: 13px;
}}
QLabel {{
    background: transparent;
    color: {c["ink"]};
}}

/* ── Bar 1: Persistent Title / Header Bar ── */
QFrame#headerBar, QFrame#brandStrip {{
    background-color: {c["chrome"]};
    border: none;
    border-bottom: 1px solid {c["border"]};
}}
QLabel#brandOrg {{
    color: {c["ink"]};
    font-size: 13px;
    font-weight: 600;
}}
QLabel#brandAppTitle {{
    color: {c["ink_secondary"]};
    font-size: 13px;
    font-weight: 500;
}}
QLabel#brandMarkFallback {{
    color: {c["brand_logo"]};
    font-size: 17px;
    font-weight: 700;
}}
QLabel#headerClock {{
    color: {c["ink_secondary"]};
    font-family: 'Cascadia Mono', 'Consolas', 'Menlo', monospace;
    font-size: 12px;
}}
QLabel#headerStatus {{
    font-size: 11px;
    font-weight: 600;
    padding: 3px 8px;
    border-radius: 3px;
    border: 1px solid {c["border"]};
    background-color: {c["main"]};
    color: {c["ink"]};
}}
QLabel#sessionStripBadge {{
    background-color: {c["main"]};
    color: {c["ink"]};
    border: 1px solid {c["border"]};
    border-radius: 3px;
    padding: 3px 9px;
    font-family: 'Cascadia Mono', 'Consolas', 'Menlo', monospace;
    font-size: 11px;
    font-weight: 600;
}}

/* ── Segmented Theme Switch & Layout Switch ── */
QFrame#segmentedHost {{
    background-color: {c["main"]};
    border: 1px solid {c["control_border"]};
    border-radius: 4px;
}}
QPushButton#segBtn {{
    background-color: transparent;
    color: {c["ink_secondary"]};
    border: none;
    border-radius: 3px;
    padding: 3px 10px;
    font-size: 12px;
    font-weight: 500;
    min-height: 22px;
}}
QPushButton#segBtn:hover {{
    color: {c["ink"]};
}}
QPushButton#segBtn[active="true"] {{
    background-color: {c["surface_selected"]};
    color: {c["text_primary"]};
    font-weight: 600;
    border: 1px solid {c["border"]};
}}

/* ── Bar 2: Flat 4-Step Linear Workflow Bar ── */
QFrame#stepBar {{
    background-color: {c["stepper"]};
    border: none;
    border-bottom: 1px solid {c["border"]};
}}
QPushButton#stepItem {{
    background-color: transparent;
    color: {c["ink_muted"]};
    border: none;
    border-bottom: 2px solid transparent;
    border-radius: 0px;
    padding: 8px 12px 6px 12px;
    font-size: 12.5px;
    font-weight: 500;
}}
QPushButton#stepItem[stepState="done"] {{
    color: {c["ink_secondary"]};
}}
QPushButton#stepItem[stepState="done"]:hover {{
    color: {c["ink"]};
}}
QPushButton#stepItem[stepState="active"] {{
    color: {c["ink"]};
    font-weight: 600;
    border-bottom: 2px solid {c["accent"]};
}}
QLabel#stepSep {{
    color: {c["ink_muted"]};
    font-size: 12px;
    padding: 0 2px;
}}

/* ── Edge-to-Edge Split Panes ── */
QFrame#hairlineDivider {{
    background-color: {c["border"]};
    border: none;
}}
QFrame#leftPane {{
    background-color: {c["main"]};
    border: none;
}}
QFrame#rightPane {{
    background-color: {c["pane"]};
    border: none;
    border-left: 1px solid {c["border"]};
}}
QFrame#wizardFooter {{
    background-color: {c["footer"]};
    border: none;
    border-top: 1px solid {c["border"]};
}}
QFrame#statusBar {{
    background-color: {c["chrome"]};
    border: none;
    border-top: 1px solid {c["border"]};
}}
QLabel#statusBarText {{
    color: {c["ink_secondary"]};
    font-size: 11.5px;
}}
QLabel#statusBarMono {{
    color: {c["ink_secondary"]};
    font-family: 'Cascadia Mono', 'Consolas', 'Menlo', monospace;
    font-size: 11.5px;
}}

/* ── Typography ── */
QLabel#pageTitleMain, QLabel#pageSectionTitle {{
    color: {c["ink"]};
    font-size: 18px;
    font-weight: 600;
}}
QLabel#paneTitle {{
    color: {c["ink"]};
    font-size: 13px;
    font-weight: 600;
}}
QLabel#pageSubtitle, QLabel#pageHint {{
    color: {c["ink_secondary"]};
    font-size: 12.5px;
}}
QLabel#pageMeta {{
    color: {c["ink_muted"]};
    font-size: 12px;
}}
QLabel#formLabel {{
    color: {c["ink_secondary"]};
    font-size: 12.5px;
    font-weight: 500;
    min-width: 136px;
}}
QLabel#monoValue {{
    color: {c["ink"]};
    font-family: 'Cascadia Mono', 'Consolas', 'Menlo', monospace;
    font-size: 12px;
    font-weight: 500;
}}
QLabel#metaErrorLabel {{
    color: {c["fail"]};
    font-size: 12px;
    font-weight: 600;
}}

/* ── Flat InfoBar (Calm Neutral + Thin Signal Hairline) ── */
QFrame#infoBar {{
    background-color: {c["bg_subtle"]};
    border: 1px solid {c["border"]};
    border-left: 2px solid {c["signal_warn"]};
    border-radius: 4px;
}}
QLabel#infoBarText {{
    color: {c["text_primary"]};
    font-size: 12.5px;
}}

/* ── Mode Radio Option Rows (Neutral Selected Surface + Subtle Left Accent) ── */
QFrame#radioOptionRow {{
    background-color: {c["bg_base"]};
    border: 1px solid {c["border"]};
    border-radius: 4px;
}}
QFrame#radioOptionRow:hover {{
    background-color: {c["bg_subtle"]};
    border-color: {c["border_strong"]};
}}
QFrame#radioOptionRow[selected="true"] {{
    background-color: {c["surface_selected"]};
    border: 1.5px solid {c["border_strong"]};
    border-left: 3px solid {c["accent"]};
    border-radius: 4px;
}}
QLabel#radioTitle {{
    color: {c["text_primary"]};
    font-size: 13.5px;
    font-weight: 600;
}}
QLabel#radioTitle[selected="true"] {{
    color: {c["text_primary"]};
    font-size: 14.5px;
    font-weight: 700;
}}
QLabel#radioDesc {{
    color: {c["text_secondary"]};
    font-size: 12.5px;
}}

/* ── Flat Setup Step Rows (Page 3) ── */
QFrame#setupRow {{
    background-color: {c["main"]};
    border: 1px solid {c["border"]};
    border-radius: 4px;
}}
QFrame#setupRow:hover {{
    background-color: {c["row_hover"]};
    border-color: {c["control_border"]};
}}
QFrame#formCard, QFrame#modeCard {{
    background-color: {c["main"]};
    border: 1px solid {c["border"]};
    border-radius: 4px;
}}
QFrame#subPanel {{
    background-color: {c["main"]};
    border: 1px solid {c["border"]};
    border-radius: 4px;
}}

/* ── Buttons ── */
QPushButton {{
    background-color: {c["control_bg"]};
    color: {c["ink"]};
    font-weight: 500;
    font-size: 12.5px;
    padding: 6px 14px;
    border: 1px solid {c["control_border"]};
    border-radius: 4px;
    min-height: 20px;
}}
QPushButton:hover {{
    background-color: {c["bg_subtle"]};
    border-color: {c["border_strong"]};
}}
QPushButton:disabled {{
    color: {c["text_muted"]};
    background-color: {c["bg_chrome"]};
    border-color: {c["border"]};
}}
QPushButton#pagePrimary, QPushButton#modeActionSeq {{
    background-color: {c["accent"]};
    color: {c["accent_fg"]};
    font-weight: 600;
    font-size: 13px;
    padding: 7px 18px;
    border: 1px solid {c["accent"]};
    border-radius: 4px;
    min-height: 22px;
}}
QPushButton#pagePrimary:hover, QPushButton#modeActionSeq:hover {{
    background-color: {c["accent_hover"]};
    border-color: {c["accent_hover"]};
}}
QPushButton#pagePrimary:disabled {{
    background-color: {c["bg_chrome"]};
    color: {c["text_muted"]};
    border-color: {c["border"]};
}}
QPushButton#pageSecondary, QPushButton#modeActionManual, QPushButton#btnSetup, QPushButton#btnOverride {{
    background-color: {c["bg_base"]};
    color: {c["text_primary"]};
    font-weight: 500;
    font-size: 12.5px;
    padding: 6px 14px;
    border: 1px solid {c["border"]};
    border-radius: 4px;
    min-height: 20px;
}}
QPushButton#pageSecondary:hover, QPushButton#btnSetup:hover, QPushButton#btnOverride:hover {{
    background-color: {c["bg_subtle"]};
    border-color: {c["border_strong"]};
}}
QPushButton#pageGhost {{
    background-color: transparent;
    color: {c["text_secondary"]};
    font-weight: 500;
    font-size: 12.5px;
    padding: 6px 12px;
    border: 1px solid transparent;
    border-radius: 4px;
}}
QPushButton#pageGhost:hover {{
    background-color: {c["bg_subtle"]};
    color: {c["text_primary"]};
    border-color: {c["border"]};
}}

/* ── Live Command Toolbar & Transport Controls (Sole Primary Accent + Monochrome) ── */
QFrame#controlBar {{
    background-color: {c["bg_subtle"]};
    border: none;
    border-bottom: 1px solid {c["border"]};
}}
QPushButton#btnStart, QPushButton#btnResume {{
    background-color: {c["accent"]};
    color: {c["accent_fg"]};
    font-weight: 600;
    font-size: 12px;
    padding: 5px 14px;
    border: 1px solid {c["accent"]};
    border-radius: 4px;
    min-height: 22px;
}}
QPushButton#btnStart:hover, QPushButton#btnResume:hover {{
    background-color: {c["accent_hover"]};
    border-color: {c["accent_hover"]};
}}
QPushButton#btnStart:disabled, QPushButton#btnResume:disabled {{
    background-color: {c["bg_chrome"]};
    color: {c["text_muted"]};
    border-color: {c["border"]};
}}
QPushButton#btnStop {{
    background-color: {c["bg_base"]};
    color: {c["signal_fail"]};
    font-weight: 600;
    font-size: 12px;
    padding: 5px 14px;
    border: 1px solid {c["border"]};
    border-radius: 4px;
    min-height: 22px;
}}
QPushButton#btnStop:hover {{
    background-color: {c["bg_subtle"]};
    border-color: {c["signal_fail"]};
}}
QPushButton#btnStop:disabled {{
    background-color: {c["bg_chrome"]};
    color: {c["text_muted"]};
    border-color: {c["border"]};
}}
QPushButton#btnPause {{
    background-color: {c["bg_base"]};
    color: {c["text_secondary"]};
    font-weight: 600;
    font-size: 12px;
    padding: 5px 14px;
    border: 1px solid {c["border"]};
    border-radius: 4px;
    min-height: 22px;
}}
QPushButton#btnPause:hover {{
    background-color: {c["bg_subtle"]};
    color: {c["text_primary"]};
    border-color: {c["border_strong"]};
}}
QPushButton#btnPause:disabled {{
    background-color: {c["bg_chrome"]};
    color: {c["text_muted"]};
    border-color: {c["border"]};
}}
QPushButton#btnManualPass {{
    background-color: {c["signal_pass"]};
    color: #FFFFFF;
    font-weight: 600;
    font-size: 12px;
    padding: 5px 14px;
    border: 1px solid {c["signal_pass"]};
    border-radius: 4px;
    min-height: 22px;
}}
QPushButton#btnManualPass:hover {{
    border-color: {c["border_strong"]};
}}
QPushButton#btnManualFail {{
    background-color: {c["bg_base"]};
    color: {c["signal_fail"]};
    font-weight: 600;
    font-size: 12px;
    padding: 5px 14px;
    border: 1px solid {c["signal_fail"]};
    border-radius: 4px;
    min-height: 22px;
}}
QPushButton#btnManualFail:hover {{
    background-color: {c["bg_subtle"]};
}}

/* ── Live 3-Column Panels ── */
QFrame#stepListPanel {{
    background-color: {c["pane"]};
    border: none;
    border-right: 1px solid {c["border"]};
}}
QLabel#stepPanelTitle {{
    color: {c["ink_secondary"]};
    font-size: 11.5px;
    font-weight: 600;
}}
QFrame#instructionPanel {{
    background-color: {c["main"]};
    border: none;
    border-right: 1px solid {c["border"]};
}}
QFrame#cameraWorkspace {{
    background-color: {c["camera_bg"]};
    border: none;
}}
QFrame#cameraStageHeader {{
    background: transparent;
    border: none;
}}
QFrame#cameraGridFrame {{
    background: transparent;
    border: none;
}}
QLabel#cameraLegend {{
    color: #D1D5DB;
    font-size: 11.5px;
    font-weight: 500;
    background: transparent;
}}
QPushButton#stageBtn {{
    background-color: #22252C;
    color: #D1D5DB;
    border: 1px solid #343944;
    border-radius: 3px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 600;
    min-height: 18px;
}}
QPushButton#stageBtn:hover {{
    background-color: #2B303A;
    color: #ECEEF2;
    border-color: #434752;
}}
QPushButton#stageBtn:disabled {{
    background-color: #181A1F;
    color: #636975;
    border-color: #262A32;
}}
QPushButton#stageBtn[active="true"] {{
    background-color: #2B303A;
    color: #ECEEF2;
    border: 1px solid #434752;
}}
QPushButton#stageBtn[active="true"]:hover {{
    background-color: #323844;
}}
QPushButton#stageBtn[railActive="true"] {{
    background-color: #2B303A;
    color: #ECEEF2;
    border: 1px solid #434752;
}}
QFrame#soloBanner {{
    background-color: #22252C;
    border: 1px solid #9D4478;
    border-radius: 3px;
}}
QLabel#soloBannerText {{
    color: #ECEEF2;
    font-size: 11.5px;
    font-weight: 600;
    background: transparent;
}}
QFrame#idlePillBar {{
    background-color: #191C22;
    border: 1px solid #2A2E37;
    border-radius: 3px;
}}
QLabel#idlePillTitle {{
    color: #9CA3AF;
    font-size: 11px;
    font-weight: 600;
    background: transparent;
}}
QPushButton#idleHealthPill {{
    background-color: #232730;
    color: #CBD5E1;
    border: 1px solid #363C49;
    border-radius: 3px;
    padding: 1px 8px;
    font-family: 'Cascadia Mono', 'Consolas', 'Menlo', monospace;
    font-size: 10.5px;
    font-weight: 600;
    min-height: 18px;
}}
QPushButton#idleHealthPill:hover {{
    background-color: #2D323E;
    color: #ECEEF2;
    border-color: #4B5563;
}}
QPushButton#idleHealthPill[laserDetected="true"] {{
    background-color: #1D3127;
    color: #4EA879;
    border: 1px solid #4EA879;
}}
QPushButton#idleHealthPill[strayLaser="true"] {{
    background-color: #351F21;
    color: #C86464;
    border: 1px solid #C86464;
}}
QFrame#cameraCell {{
    background-color: #121418;
    border: 1px solid #2A2E37;
    border-radius: 3px;
}}
QFrame#cameraCell[stepRole="input"] {{
    border: 1.5px solid #5A8FB8;
}}
QFrame#cameraCell[stepRole="output"] {{
    border: 1.5px solid #B88B42;
}}
QFrame#cameraCell[stepRole="both"] {{
    border: 1.5px solid #5A8FB8;
}}
QFrame#cameraCell[laserDetected="true"] {{
    border: 1.5px solid #4EA879;
}}
QFrame#cameraCell[strayLaser="true"] {{
    border: 1.5px solid #C86464;
}}
QFrame#cameraTileHeader {{
    background-color: #1B1E24;
    border: none;
    border-bottom: 1px solid #262A32;
}}
QLabel#tileFaceLabel {{
    color: #ECEEF2;
    font-size: 10.5px;
    font-weight: 600;
    background: transparent;
}}
QLabel#tileTargetLabel {{
    color: #CBD5E1;
    font-size: 10.5px;
    font-weight: 500;
    background: transparent;
}}
QLabel#tileFpsLabel {{
    color: #9CA3AF;
    font-family: 'Cascadia Mono', 'Consolas', 'Menlo', monospace;
    font-size: 10px;
    font-weight: 600;
    background: transparent;
}}
QLabel#tileRoleBadge {{
    font-size: 9.5px;
    font-weight: 700;
    padding: 1px 5px;
    border-radius: 2px;
}}
QLabel#tileTrackBadge {{
    font-family: 'Cascadia Mono', 'Consolas', 'Menlo', monospace;
    font-size: 9.5px;
    font-weight: 700;
    padding: 1px 5px;
    border-radius: 2px;
}}
QFrame#insertCard {{
    background-color: {c["bg_subtle"]};
    border: 1px solid {c["border"]};
    border-left: 2px solid {c["signal_info"]};
    border-radius: 4px;
}}
QFrame#expectCard {{
    background-color: {c["bg_subtle"]};
    border: 1px solid {c["border"]};
    border-left: 2px solid {c["signal_warn"]};
    border-radius: 4px;
}}

/* ── Inputs, Combos, Tables, Progress Bars ── */
QLineEdit, QTextEdit, QSpinBox, QDoubleSpinBox {{
    background-color: {c["bg_base"]};
    color: {c["text_primary"]};
    border: 1px solid {c["border"]};
    border-radius: 4px;
    padding: 5px 9px;
    selection-background-color: {c["accent"]};
    selection-color: #FFFFFF;
}}
QLineEdit:focus, QTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border: 1.5px solid {c["border_strong"]};
}}
QLineEdit[missing="true"] {{
    border: 1.5px solid {c["signal_fail"]};
    background-color: {c["bg_base"]};
}}
QComboBox, QComboBox#pageCombo {{
    background-color: {c["bg_base"]};
    color: {c["text_primary"]};
    border: 1px solid {c["border"]};
    border-radius: 4px;
    padding: 5px 10px;
    font-size: 13px;
    min-height: 22px;
}}
QComboBox:hover, QComboBox#pageCombo:hover {{
    border-color: {c["border_strong"]};
}}
QComboBox:focus, QComboBox#pageCombo:focus {{
    border: 1.5px solid {c["border_strong"]};
}}
QComboBox::drop-down {{
    border: none;
    width: 24px;
}}
QComboBox QAbstractItemView {{
    background-color: {c["main"]};
    color: {c["ink"]};
    selection-background-color: {c["accent"]};
    selection-color: #FFFFFF;
    border: 1px solid {c["border"]};
    padding: 2px;
}}
QTableWidget, QListWidget {{
    background-color: {c["main"]};
    color: {c["ink"]};
    border: 1px solid {c["border"]};
    border-radius: 4px;
    gridline-color: {c["border_subtle"]};
    selection-background-color: {c["row_selected"]};
    selection-color: {c["ink"]};
}}
QHeaderView::section {{
    background-color: {c["pane"]};
    color: {c["ink_secondary"]};
    border: none;
    border-right: 1px solid {c["border_subtle"]};
    border-bottom: 1px solid {c["border"]};
    padding: 6px 8px;
    font-size: 11.5px;
    font-weight: 600;
}}
QGroupBox {{
    color: {c["ink"]};
    border: 1px solid {c["border"]};
    border-radius: 4px;
    margin-top: 10px;
    padding-top: 8px;
    font-weight: 600;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 4px;
}}
QCheckBox, QRadioButton {{
    color: {c["ink"]};
    spacing: 8px;
}}
QProgressBar {{
    background-color: {c["pane"]};
    border: 1px solid {c["border"]};
    border-radius: 3px;
    text-align: center;
    color: {c["ink"]};
    font-family: 'Cascadia Mono', 'Consolas', 'Menlo', monospace;
    font-size: 11px;
    font-weight: 600;
    height: 20px;
}}
QProgressBar::chunk {{
    background-color: {c["text_secondary"]};
    border-radius: 2px;
}}
QScrollArea {{
    background: transparent;
    border: none;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 0;
}}
QScrollBar::handle:vertical {{
    background: {c["control_border"]};
    border-radius: 4px;
    min-height: 24px;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 8px;
    margin: 0;
}}
QScrollBar::handle:horizontal {{
    background: {c["control_border"]};
    border-radius: 4px;
    min-width: 24px;
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0px;
}}
QWidget#sessionBusyOverlay {{
    background-color: {c["overlay_scrim"]};
}}
"""


def status_pill_qss(state: str, theme: Optional[str] = None) -> str:
    c = theme_tokens(theme)
    s = str(state or "stopped").lower()
    if s in ("running", "pass", "ready"):
        fg = c["signal_pass"]
    elif s in ("paused", "warn"):
        fg = c["signal_warn"]
    elif s == "fail":
        fg = c["signal_fail"]
    else:
        fg = c["text_secondary"]
    return (
        f"background-color: {c['bg_base']}; color: {fg}; border: 1px solid {c['border']}; "
        "border-radius: 3px; padding: 3px 8px; font-size: 11px; font-weight: 600;"
    )


# ──────────────────────────────────────────────
# Crisp Monochrome Vector SVG Icons (Zero Emojis)
# ──────────────────────────────────────────────

_SVG_ICONS: Dict[str, str] = {
    "play": '<polygon points="6 4 20 12 6 20 6 4" fill="currentColor" stroke="none"/>',
    "stop": '<rect x="5" y="5" width="14" height="14" rx="1.5" fill="currentColor" stroke="none"/>',
    "pause": '<rect x="6" y="4" width="4" height="16" rx="1" fill="currentColor" stroke="none"/><rect x="14" y="4" width="4" height="16" rx="1" fill="currentColor" stroke="none"/>',
    "resume": '<polygon points="5 4 15 12 5 20 5 4" fill="currentColor" stroke="none"/><line x1="18" y1="4" x2="18" y2="20"/>',
    "override": '<path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 1 1 3 3L7 19l-4 1 1-4 12.5-12.5z"/>',
    "volume_on": '<polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/>',
    "volume_off": '<polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><line x1="23" y1="9" x2="17" y2="15"/><line x1="17" y1="9" x2="23" y2="15"/>',
    "grid": '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
    "focus": '<rect x="3" y="3" width="18" height="11" rx="1"/><rect x="3" y="17" width="5" height="4" rx="1"/><rect x="9.5" y="17" width="5" height="4" rx="1"/><rect x="16" y="17" width="5" height="4" rx="1"/>',
    "chevron_left": '<polyline points="15 18 9 12 15 6"/>',
    "chevron_right": '<polyline points="9 18 15 12 9 6"/>',
    "check": '<polyline points="20 6 9 17 4 12"/>',
    "x": '<line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>',
    "alert": '<path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/>',
    "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>',
    "moon": '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>',
    "camera": '<path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z"/><circle cx="12" cy="13" r="4"/>',
    "plus": '<line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/>',
    "copy": '<rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>',
    "trash": '<polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/><path d="M10 11v6"/><path d="M14 11v6"/>',
    "refresh": '<polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/>',
    "home": '<path d="M3 9l9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><polyline points="9 22 9 12 15 12 15 22"/>',
    "crosshair": '<circle cx="12" cy="12" r="7"/><line x1="12" y1="2" x2="12" y2="6"/><line x1="12" y1="18" x2="12" y2="22"/><line x1="2" y1="12" x2="6" y2="12"/><line x1="18" y1="12" x2="22" y2="12"/>',
    "lock": '<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
    "pin": '<path d="M12 17v5"/><path d="M8 4h8l-1 6 3 3H6l3-3-1-6z"/>',
    "layers": '<rect x="3" y="3" width="18" height="11" rx="1"/><line x1="3" y1="19" x2="21" y2="19"/>',
}


def make_svg_icon(name: str, color: Optional[str] = None, size: int = 16) -> QIcon:
    """Render a crisp vector SVG icon to QIcon at the requested pixel size."""
    body = _SVG_ICONS.get(name, "")
    if not body:
        return QIcon()
    stroke = color or theme_tokens()["ink"]
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" '
        f'viewBox="0 0 24 24">'
        f'<g fill="none" stroke="{stroke}" stroke-width="2" '
        f'stroke-linecap="round" stroke-linejoin="round">'
        f'{body.replace("currentColor", stroke)}</g></svg>'
    )
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    pm = QPixmap(size * 2, size * 2)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    renderer.render(painter, QRectF(0.0, 0.0, float(size), float(size)))
    painter.end()
    return QIcon(pm)


# ──────────────────────────────────────────────
# Official Godrej Vector SVG Logo Widget
# ──────────────────────────────────────────────

def _find_godrej_svg_path(project_root: Optional[str] = None) -> Optional[str]:
    candidates = []
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(os.path.join(os.path.abspath(str(meipass)), "assets", "godrej-logo.svg"))
        candidates.append(
            os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "assets", "godrej-logo.svg")
        )
    if project_root:
        candidates.append(os.path.join(project_root, "assets", "godrej-logo.svg"))
    here = os.path.dirname(os.path.abspath(__file__))
    candidates.append(os.path.normpath(os.path.join(here, "..", "assets", "godrej-logo.svg")))
    candidates.append(os.path.join(os.getcwd(), "assets", "godrej-logo.svg"))
    for p in candidates:
        if os.path.isfile(p):
            return p
    return None


class GodrejLogoWidget(QSvgWidget):
    """Crisp theme-adaptive official Godrej SVG wordmark (20px height)."""

    def __init__(self, project_root: Optional[str] = None, height_px: int = 22, parent=None):
        super().__init__(parent)
        self._height_px = height_px
        self._raw_svg = ""
        path = _find_godrej_svg_path(project_root)
        if path:
            try:
                with open(path, "r", encoding="utf-8") as f:
                    self._raw_svg = f.read()
            except OSError:
                self._raw_svg = ""
        self.setFixedSize(QSize(int(round(height_px * 2.08)), height_px))
        self.apply_theme(get_theme())

    @property
    def has_svg(self) -> bool:
        return bool(self._raw_svg)

    def apply_theme(self, theme: Optional[str] = None) -> None:
        if not self._raw_svg:
            return
        color = theme_tokens(theme)["brand_logo"]
        colored = self._raw_svg.replace("currentColor", color)
        self.load(QByteArray(colored.encode("utf-8")))


# ──────────────────────────────────────────────
# Isometric 6-Face Optical Cell Face Map (SVG)
# ──────────────────────────────────────────────

def build_optical_cell_svg(
    mapped_faces: Optional[Iterable[str]] = None,
    theme: Optional[str] = None,
) -> str:
    """Build the clean CAD-style Isometric 6-Face Optical Cell Face Map SVG."""
    c = theme_tokens(theme)
    mapped: Set[str] = {str(f).upper() for f in (mapped_faces if mapped_faces is not None else "ABCDEF")}

    def face_node(letter: str, x: int, y: int, lx1: int, ly1: int, lx2: int, ly2: int) -> str:
        ok = letter in mapped
        ray_color = c["cad_ray"] if ok else c["warn"]
        ray_dash = "" if ok else 'stroke-dasharray="4 3"'
        box_bg = c["cad_node_bg"] if ok else c["cad_node_warn_bg"]
        box_stroke = c["border"] if ok else c["warn"]
        dot_color = c["pass"] if ok else c["warn"]
        sub_txt = "Mapped" if ok else "Unassigned"
        sub_color = c["ink_muted"] if ok else c["warn"]
        return (
            f'<line x1="{lx1}" y1="{ly1}" x2="{lx2}" y2="{ly2}" stroke="{ray_color}" stroke-width="1.2" {ray_dash}/>'
            f'<circle cx="{lx2}" cy="{ly2}" r="2.2" fill="{ray_color}"/>'
            f'<g>'
            f'<rect x="{x}" y="{y}" width="84" height="32" rx="3" fill="{box_bg}" stroke="{box_stroke}" stroke-width="1.1"/>'
            f'<circle cx="{x + 12}" cy="{y + 11}" r="3.2" fill="{dot_color}"/>'
            f'<text x="{x + 21}" y="{y + 15}" font-family="Segoe UI, sans-serif" font-size="11.5" font-weight="600" fill="{c["ink"]}">Face {letter}</text>'
            f'<text x="{x + 21}" y="{y + 27}" font-family="Cascadia Mono, Consolas, monospace" font-size="9.5" fill="{sub_color}">{sub_txt}</text>'
            f'</g>'
        )

    nodes = "".join([
        face_node("A", 138, 6, 180, 38, 180, 68),
        face_node("B", 12, 68, 96, 84, 134, 98),
        face_node("C", 264, 68, 264, 84, 226, 98),
        face_node("D", 12, 144, 96, 158, 134, 144),
        face_node("E", 264, 144, 264, 158, 226, 144),
        face_node("F", 138, 198, 180, 198, 180, 168),
    ])

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 360 236">'
        f'<line x1="180" y1="38" x2="180" y2="198" stroke="{c["border_subtle"]}" stroke-width="1" stroke-dasharray="2 4"/>'
        f'<line x1="92" y1="117" x2="268" y2="117" stroke="{c["border_subtle"]}" stroke-width="1" stroke-dasharray="2 4"/>'
        f'<polygon points="180,60 236,84 180,108 124,84" fill="{c["cad_top"]}" stroke="{c["cad_stroke"]}" stroke-width="1.35" stroke-linejoin="round"/>'
        f'<polygon points="124,84 180,108 180,174 124,150" fill="{c["cad_left"]}" stroke="{c["cad_stroke"]}" stroke-width="1.35" stroke-linejoin="round"/>'
        f'<polygon points="180,108 236,84 236,150 180,174" fill="{c["cad_right"]}" stroke="{c["cad_stroke"]}" stroke-width="1.35" stroke-linejoin="round"/>'
        f'<g stroke="{c["cad_hidden"]}" stroke-width="1" stroke-dasharray="3 3" fill="none">'
        f'<line x1="180" y1="60" x2="180" y2="126"/>'
        f'<line x1="180" y1="126" x2="124" y2="150"/>'
        f'<line x1="180" y1="126" x2="236" y2="150"/>'
        f'</g>'
        f'<g fill="{c["cad_bore"]}" stroke="{c["cad_stroke"]}" stroke-width="0.9">'
        f'<ellipse cx="163" cy="83" rx="6" ry="3.2"/>'
        f'<ellipse cx="180" cy="75" rx="5" ry="2.7"/>'
        f'<ellipse cx="197" cy="83" rx="6" ry="3.2"/>'
        f'<ellipse cx="180" cy="92" rx="5.5" ry="3"/>'
        f'<ellipse cx="143" cy="119" rx="4.2" ry="6.2" transform="rotate(-22 143 119)"/>'
        f'<ellipse cx="162" cy="134" rx="4.2" ry="6.2" transform="rotate(-22 162 134)"/>'
        f'<ellipse cx="217" cy="119" rx="4.2" ry="6.2" transform="rotate(22 217 119)"/>'
        f'<ellipse cx="198" cy="134" rx="4.2" ry="6.2" transform="rotate(22 198 134)"/>'
        f'</g>'
        f'{nodes}'
        f'</svg>'
    )


class OpticalCellFaceMapWidget(QSvgWidget):
    """Live Isometric 6-Face Optical Cell Face Map widget synced to camera mapping + theme."""

    def __init__(self, mapped_faces: Optional[Iterable[str]] = None, parent=None):
        super().__init__(parent)
        self._mapped_faces: Set[str] = {str(f).upper() for f in (mapped_faces if mapped_faces is not None else "ABCDEF")}
        self._theme: str = get_theme()
        self.setMinimumSize(300, 200)
        self.setMaximumHeight(260)
        self._rerender()

    def set_mapped_faces(self, mapped_faces: Iterable[str]) -> None:
        self._mapped_faces = {str(f).upper() for f in mapped_faces}
        self._rerender()

    def apply_theme(self, theme: Optional[str] = None) -> None:
        self._theme = normalize_theme(theme or get_theme())
        self._rerender()

    def _rerender(self) -> None:
        svg = build_optical_cell_svg(self._mapped_faces, self._theme)
        self.load(QByteArray(svg.encode("utf-8")))
