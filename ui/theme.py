"""Три темы оформления (как в утверждённом макете) и таблица стилей Qt для них."""
from __future__ import annotations

import sys
from dataclasses import dataclass

from core import tools


@dataclass(frozen=True)
class Palette:
    key: str
    label: str
    bg: str
    chrome: str
    panel: str
    card: str
    input: str
    soft: str
    border: str
    text: str
    muted: str
    accent: str
    accent_hover: str
    on_accent: str
    bar: str
    link: str
    warn: str
    ok: str
    danger: str
    dark: bool


THEMES: dict[str, Palette] = {p.key: p for p in [
    Palette("dark", "Тёмная", bg="#1C1B19", chrome="#161513", panel="#22211E", card="#2A2926",
            input="#1F1E1B", soft="#35332F", border="#3A3834", text="#F2F0EB", muted="#ABA79E",
            accent="#E8833A", accent_hover="#F0954F", on_accent="#1C1B19", bar="#E8833A", link="#F0A266",
            warn="#F2B347", ok="#7FC98B", danger="#F07F72", dark=True),
    Palette("light", "Светлая", bg="#F1F2F4", chrome="#E6E8EB", panel="#F8F9FA", card="#FFFFFF",
            input="#FFFFFF", soft="#E7E9ED", border="#D9DCE1", text="#1E2227", muted="#5C636D",
            accent="#3A414B", accent_hover="#4B535F", on_accent="#FFFFFF", bar="#4B5563", link="#2F3640",
            warn="#946200", ok="#2E7D3E", danger="#B42318", dark=False),
    Palette("navy", "Тёмно-синяя", bg="#080E1A", chrome="#050A13", panel="#0B1322", card="#0F192C",
            input="#070D18", soft="#16233B", border="#1B2A44", text="#E4EAF5", muted="#97A7C2",
            accent="#2A62C4", accent_hover="#3471D6", on_accent="#FFFFFF", bar="#4A86E8", link="#78A8F5",
            warn="#EBB944", ok="#74C796", danger="#F08A80", dark=True),
]}
DEFAULT_THEME = "dark"


def _assets(p: Palette) -> dict[str, str]:
    """Маленькие SVG для галочек и стрелок: Qt-стили принимают картинки только файлами."""
    folder = tools.data_dir() / "theme" / p.key
    folder.mkdir(parents=True, exist_ok=True)
    files = {
        "check": f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M5 12l5 5 9-10" '
                 f'fill="none" stroke="{p.on_accent}" stroke-width="3" stroke-linecap="round" '
                 f'stroke-linejoin="round"/></svg>',
        "chevron": f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M6 9l6 6 6-6" '
                   f'fill="none" stroke="{p.muted}" stroke-width="2.4" stroke-linecap="round" '
                   f'stroke-linejoin="round"/></svg>',
    }
    out = {}
    for name, svg in files.items():
        path = folder / f"{name}.svg"
        try:
            if not path.exists() or path.read_text(encoding="utf-8") != svg:
                path.write_text(svg, encoding="utf-8")
        except OSError:
            pass
        out[name] = path.as_posix()
    return out


def stylesheet(p: Palette) -> str:
    a = _assets(p)
    return f"""
* {{ font-family: "Segoe UI Variable Text", "Segoe UI", sans-serif; font-size: 10pt; color: {p.text}; }}
QMainWindow, QDialog, #Root {{ background: {p.bg}; }}
QWidget#Root {{ background: {p.bg}; }}
QLabel {{ background: transparent; }}

#Panel {{ background: {p.panel}; border-left: 1px solid {p.border}; }}
#PanelFooter {{ background: {p.panel}; border-top: 1px solid {p.border}; }}
#Footer {{ border-top: 1px solid {p.border}; }}

#Card {{ background: {p.card}; border: 1px solid {p.border}; border-radius: 10px; }}
#Card QWidget {{ background: transparent; }}
#Thumb {{ background: {p.soft}; border-radius: 8px; }}

QLabel#Title {{ font-size: 14pt; font-weight: 600; }}
QLabel#Name {{ font-weight: 600; }}
QLabel#Muted, QLabel#Meta {{ color: {p.muted}; }}
QLabel#Meta {{ font-size: 9pt; }}
QLabel#Section {{ color: {p.muted}; font-size: 8pt; font-weight: 600; }}
QLabel#Badge {{ background: {p.soft}; color: {p.muted}; border-radius: 9px; padding: 1px 8px;
                font-size: 8pt; font-weight: 600; }}
QLabel#Chip {{ background: {p.soft}; border-radius: 7px; padding: 5px 10px; font-weight: 600; }}
QLabel#Warn {{ color: {p.warn}; font-size: 9pt; }}
QLabel#Danger {{ color: {p.danger}; font-size: 9pt; }}
QLabel#Ok {{ color: {p.ok}; font-size: 9pt; }}
QLabel#Pct {{ font-weight: 600; }}
QLabel#Hint {{ color: {p.muted}; }}
QLabel#DropTitle {{ font-size: 13pt; font-weight: 600; }}

QPushButton {{ background: {p.card}; border: 1px solid {p.border}; border-radius: 8px;
               padding: 7px 14px; }}
QPushButton:hover {{ border-color: {p.muted}; }}
QPushButton:disabled {{ color: {p.muted}; }}
QPushButton#Ghost, QToolButton#Ghost {{ background: transparent; border: none; color: {p.muted}; padding: 6px 10px; }}
QPushButton#Ghost:hover, QToolButton#Ghost:hover {{ color: {p.text}; }}
QPushButton#Link {{ background: transparent; border: none; color: {p.link}; font-weight: 600; padding: 4px 6px; min-width: 0; }}
QPushButton#Link:hover {{ text-decoration: underline; }}
QPushButton#Accent {{ background: {p.accent}; color: {p.on_accent}; border: none; border-radius: 9px;
                      font-size: 11pt; font-weight: 600; padding: 12px; }}
QPushButton#Accent:hover {{ background: {p.accent_hover}; }}
QPushButton#Accent:disabled {{ background: {p.soft}; color: {p.muted}; }}
QToolButton#Icon {{ background: transparent; border: none; border-radius: 6px; padding: 4px; }}
QToolButton#Icon:hover {{ background: {p.soft}; }}

#SegBox {{ background: {p.input}; border: 1px solid {p.border}; border-radius: 9px; }}
QPushButton#Seg {{ background: transparent; border: none; border-radius: 7px; color: {p.muted};
                   font-weight: 600; padding: 7px; }}
QPushButton#Seg:checked {{ background: {p.accent}; color: {p.on_accent}; }}

QToolButton#Format {{ background: {p.input}; border: 1px solid {p.border}; border-radius: 7px;
                      padding: 6px 28px 6px 10px; font-weight: 600; }}
QToolButton#Format:hover {{ border-color: {p.muted}; }}
QToolButton#Format::menu-indicator {{ image: url("{a['chevron']}"); subcontrol-origin: padding;
                                      subcontrol-position: center right; right: 9px; width: 12px; height: 12px; }}
QToolButton#Theme {{ background: transparent; border: 1px solid {p.border}; border-radius: 6px;
                     padding: 5px 10px; color: {p.muted}; }}
QToolButton#Theme::menu-indicator {{ image: none; width: 0; }}

QMenu {{ background: {p.card}; border: 1px solid {p.border}; padding: 6px; }}
QMenu::item {{ padding: 6px 28px 6px 12px; border-radius: 5px; }}
QMenu::item:selected {{ background: {p.soft}; }}
QMenu::item:disabled {{ color: {p.muted}; }}
QMenu::separator {{ height: 1px; background: {p.border}; margin: 5px 6px; }}

QComboBox {{ background: {p.input}; border: 1px solid {p.border}; border-radius: 7px; padding: 5px 10px;
             min-width: 140px; }}
QComboBox:hover {{ border-color: {p.muted}; }}
QComboBox::drop-down {{ border: none; width: 26px; }}
QComboBox::down-arrow {{ image: url("{a['chevron']}"); width: 12px; height: 12px; }}
QComboBox QAbstractItemView {{ background: {p.card}; border: 1px solid {p.border}; outline: none;
                               selection-background-color: {p.soft}; selection-color: {p.text}; padding: 4px; }}

QCheckBox {{ spacing: 10px; background: transparent; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid {p.border}; border-radius: 4px;
                        background: {p.input}; }}
QCheckBox::indicator:hover {{ border-color: {p.muted}; }}
QCheckBox::indicator:checked {{ background: {p.accent}; border-color: {p.accent}; image: url("{a['check']}"); }}

QProgressBar {{ background: {p.soft}; border: none; border-radius: 3px; min-height: 6px; max-height: 6px; }}
QProgressBar::chunk {{ background: {p.bar}; border-radius: 3px; }}

QScrollArea {{ border: none; background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {p.soft}; border-radius: 3px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {p.border}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}

#DropZone {{ border: 2px dashed {p.border}; border-radius: 12px; background: transparent; }}
#DropZone[active="true"] {{ border-color: {p.accent}; }}
#DropStrip {{ border: 1px dashed {p.border}; border-radius: 10px; background: transparent; }}
#DropStrip[active="true"] {{ border-color: {p.accent}; }}

#Dialog {{ background: {p.panel}; }}
#NoteBox {{ background: {p.card}; border: 1px solid {p.border}; border-radius: 9px; }}

QToolTip {{ background: {p.card}; color: {p.text}; border: 1px solid {p.border}; padding: 6px; }}
QMessageBox {{ background: {p.panel}; }}
"""


def apply_palette(app, p: Palette) -> None:
    """Палитра Qt — для того, что стили не перекрашивают сами (выделение, всплывающие списки)."""
    from PySide6.QtGui import QColor, QPalette
    pal = QPalette()
    roles = {
        QPalette.Window: p.bg, QPalette.WindowText: p.text, QPalette.Base: p.input,
        QPalette.AlternateBase: p.card, QPalette.Text: p.text, QPalette.Button: p.card,
        QPalette.ButtonText: p.text, QPalette.Highlight: p.accent, QPalette.HighlightedText: p.on_accent,
        QPalette.ToolTipBase: p.card, QPalette.ToolTipText: p.text, QPalette.PlaceholderText: p.muted,
        QPalette.Link: p.link, QPalette.Mid: p.border, QPalette.Midlight: p.soft, QPalette.Dark: p.chrome,
        QPalette.Light: p.soft, QPalette.Shadow: p.chrome,
    }
    for role, color in roles.items():
        pal.setColor(role, QColor(color))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        pal.setColor(QPalette.Disabled, role, QColor(p.muted))
    app.setPalette(pal)
    app.setStyleSheet(stylesheet(p))


def apply_title_bar(widget, p: Palette) -> None:
    """Окрашивает заголовок окна Windows под тему (Windows 10 — тёмный/светлый, Windows 11 — точный цвет)."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        hwnd = int(widget.winId())
        dwm = ctypes.windll.dwmapi

        def colorref(hex_color: str) -> ctypes.c_int:
            r, g, b = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
            return ctypes.c_int(r | (g << 8) | (b << 16))

        dark = ctypes.c_int(1 if p.dark else 0)
        for attr in (20, 19):   # DWMWA_USE_IMMERSIVE_DARK_MODE (новые и старые сборки Windows 10)
            if dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(dark), 4) == 0:
                break
        caption, text = colorref(p.chrome), colorref(p.text)
        dwm.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(caption), 4)   # цвет заголовка (Windows 11)
        dwm.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(text), 4)      # цвет текста заголовка
        border = colorref(p.border)
        dwm.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(border), 4)    # цвет рамки
    except Exception:
        pass
