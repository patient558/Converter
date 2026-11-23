"""Поиск внешних программ (FFmpeg, ExifTool, Pandoc, LibreOffice) и Python-библиотек.

Порядок поиска программы:
  1. переменная окружения CONVERTER_<ИМЯ> (например CONVERTER_FFMPEG=C:\\ffmpeg\\ffmpeg.exe);
  2. папка bin рядом с программой — туда их положит установщик;
  3. системный PATH;
  4. для LibreOffice — реестр Windows и стандартные папки установки.
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
from functools import cache
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"
EXE = ".exe" if IS_WINDOWS else ""

# Не показывать чёрные окна консоли при запуске ffmpeg и т.п. из оконной программы.
NO_WINDOW = subprocess.CREATE_NO_WINDOW if IS_WINDOWS else 0


def app_dir() -> Path:
    """Папка программы (работает и для собранного .exe)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


def bin_dir() -> Path:
    return app_dir() / "bin"


def data_dir() -> Path:
    """Папка для кэша и настроек: %LOCALAPPDATA%\\Converter."""
    base = os.environ.get("LOCALAPPDATA") if IS_WINDOWS else os.environ.get("XDG_CACHE_HOME")
    path = Path(base or Path.home() / ".cache") / "Converter"
    path.mkdir(parents=True, exist_ok=True)
    return path


class ToolMissing(RuntimeError):
    """Не найдена внешняя программа или библиотека, нужная для конвертации."""

    def __init__(self, tool: str, purpose: str):
        self.tool = tool
        self.purpose = purpose
        super().__init__(f"Не найден компонент «{tool}» — он нужен для: {purpose}.")


_BIN_NAMES = {
    "ffmpeg": ["ffmpeg"],
    "ffprobe": ["ffprobe"],
    "exiftool": ["exiftool"],   # версия «exiftool(-k).exe» ждёт нажатия Enter — её нужно переименовать
    "pandoc": ["pandoc"],
    "soffice": ["soffice"],
    "dcraw_emu": ["dcraw_emu"],
}
_PURPOSE = {
    "ffmpeg": "видео и аудио",
    "ffprobe": "анализ видео и аудио",
    "exiftool": "полный перенос метаданных изображений",
    "pandoc": "Markdown, HTML и EPUB",
    "soffice": "документы, таблицы и презентации (LibreOffice)",
    "dcraw_emu": "RAW-снимки с камер (если не установлен rawpy)",
}


def _libreoffice_candidates() -> list[Path]:
    paths: list[Path] = []
    if IS_WINDOWS:
        try:
            import winreg
            for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                for key in (r"SOFTWARE\LibreOffice\UNO\InstallPath",
                            r"SOFTWARE\WOW6432Node\LibreOffice\UNO\InstallPath"):
                    try:
                        with winreg.OpenKey(root, key) as k:
                            value, _ = winreg.QueryValueEx(k, "")
                            paths.append(Path(value) / "soffice.exe")
                    except OSError:
                        pass
        except ImportError:
            pass
        for env in ("ProgramFiles", "ProgramFiles(x86)"):
            if os.environ.get(env):
                paths.append(Path(os.environ[env]) / "LibreOffice" / "program" / "soffice.exe")
        paths.append(bin_dir() / "LibreOffice" / "program" / "soffice.exe")
    else:
        paths += [Path("/usr/bin/soffice"), Path("/usr/lib/libreoffice/program/soffice"),
                  Path("/Applications/LibreOffice.app/Contents/MacOS/soffice")]
    return paths


def _registry_path_dirs() -> list[Path]:
    """Актуальный PATH из реестра Windows.

    Программа, запущенная до установки FFmpeg и т.п., видит старый PATH. Реестр
    же обновляется сразу, поэтому читаем его — и новые программы находятся без
    перезапуска терминала или компьютера.
    """
    if not IS_WINDOWS:
        return []
    import winreg
    dirs: list[Path] = []
    for root, key in ((winreg.HKEY_CURRENT_USER, r"Environment"),
                      (winreg.HKEY_LOCAL_MACHINE,
                       r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment")):
        try:
            with winreg.OpenKey(root, key) as k:
                value, _ = winreg.QueryValueEx(k, "Path")
        except OSError:
            continue
        for part in str(value).split(";"):
            if part.strip():
                dirs.append(Path(os.path.expandvars(part.strip())))
    return dirs


def _known_dirs(name: str) -> list[Path]:
    """Папки, куда эти программы ставят winget и их собственные установщики."""
    if not IS_WINDOWS:
        return []
    local = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    program_files = [Path(os.environ[e]) for e in ("ProgramFiles", "ProgramFiles(x86)") if os.environ.get(e)]
    dirs = [local / "Microsoft" / "WinGet" / "Links"]
    if name in ("ffmpeg", "ffprobe"):
        packages = local / "Microsoft" / "WinGet" / "Packages"
        dirs += sorted(packages.glob("Gyan.FFmpeg*/*/bin"), reverse=True)
        dirs += [pf / "ffmpeg" / "bin" for pf in program_files]
    elif name == "pandoc":
        dirs += [local / "Pandoc"] + [pf / "Pandoc" for pf in program_files]
    elif name == "exiftool":
        dirs += [pf / "ExifTool" for pf in program_files] + [local / "Programs" / "ExifTool"]
    return dirs


@cache
def find_tool(name: str) -> Path | None:
    override = os.environ.get(f"CONVERTER_{name.upper()}")
    if override and Path(override).is_file():
        return Path(override)
    for candidate in _BIN_NAMES[name]:
        local = bin_dir() / f"{candidate}{EXE}"
        if local.is_file():
            return local
        found = shutil.which(candidate)
        if found:
            return Path(found)
    if name == "soffice":
        for p in _libreoffice_candidates():
            if p.is_file():
                return p
    for folder in _registry_path_dirs() + _known_dirs(name):
        for candidate in _BIN_NAMES[name]:
            p = folder / f"{candidate}{EXE}"
            try:
                if p.is_file():
                    return p
            except OSError:
                pass
    return None


def require_tool(name: str) -> Path:
    path = find_tool(name)
    if path is None:
        raise ToolMissing(name, _PURPOSE[name])
    return path


@cache
def has_module(module: str) -> bool:
    return importlib.util.find_spec(module) is not None


_MODULE_PURPOSE = {
    "PIL": "изображения (Pillow)",
    "pillow_heif": "фото HEIC/HEIF",
    "rawpy": "RAW-снимки с камер",
    "fitz": "PDF ↔ изображения (PyMuPDF)",
    "pdf2docx": "PDF → Word",
}


def require_module(module: str) -> None:
    if not has_module(module):
        raise ToolMissing(module, _MODULE_PURPOSE.get(module, module))


def run(args: list[str | os.PathLike], *, timeout: float | None = None,
        cwd: str | os.PathLike | None = None) -> subprocess.CompletedProcess:
    """Запуск внешней программы без окна консоли, вывод в UTF-8."""
    return subprocess.run([str(a) for a in args], capture_output=True, timeout=timeout, cwd=cwd,
                          creationflags=NO_WINDOW, encoding="utf-8", errors="replace")


def status() -> dict[str, str | None]:
    """Сводка: что установлено. Пригодится для экрана настроек."""
    result: dict[str, str | None] = {n: str(p) if (p := find_tool(n)) else None for n in _BIN_NAMES}
    for m in _MODULE_PURPOSE:
        result[m] = "установлен" if has_module(m) else None
    return result
