"""Фоновая подготовка файла для карточки: анализ, миниатюра, формат по умолчанию."""
from __future__ import annotations

import io
import subprocess
from pathlib import Path

from core import analyze, targets_for, tools
from core.formats import Category, DOC_FORMATS, DocFamily
from core.probe import MediaInfo, open_image

THUMB_PX = 96


def analyze_file(path: Path) -> tuple[MediaInfo | None, str | None, bytes | None]:
    try:
        info = analyze(path)
    except Exception as exc:          # отдельный файл не должен ронять программу
        return None, str(exc) or "Не удалось прочитать файл", None
    try:
        thumb = make_thumbnail(info)
    except Exception:
        thumb = None
    return info, None, thumb


def make_thumbnail(info: MediaInfo) -> bytes | None:
    if info.category == Category.IMAGE:
        from PIL import ImageOps
        img = open_image(info.path)
        try:
            img.seek(0)
            frame = img.copy()
        finally:
            img.close()
        if info.ext not in ("tiff", "raw"):        # TIFF и RAW уже повёрнуты при чтении
            frame = ImageOps.exif_transpose(frame)
        frame = frame.convert("RGBA")
        frame.thumbnail((THUMB_PX * 2, THUMB_PX * 2))
        buf = io.BytesIO()
        frame.save(buf, format="PNG")
        return buf.getvalue()

    if info.category in (Category.VIDEO, Category.AUDIO):
        has_picture = info.video or info.cover
        if not has_picture:
            return None
        ffmpeg = tools.find_tool("ffmpeg")
        if ffmpeg is None:
            return None
        seek = min(1.0, info.duration / 2) if info.category == Category.VIDEO and info.duration else 0
        args = [str(ffmpeg), "-hide_banner", "-v", "error", "-ss", f"{seek:.2f}", "-i", str(info.path),
                "-map", "0:v:0", "-frames:v", "1",
                "-vf", f"scale={THUMB_PX * 2}:{THUMB_PX * 2}:force_original_aspect_ratio=increase",
                "-f", "image2pipe", "-c:v", "png", "pipe:1"]
        proc = subprocess.run(args, capture_output=True, timeout=30, creationflags=tools.NO_WINDOW)
        return (proc.stdout or None) if proc.returncode == 0 else None

    if info.ext == "pdf" and tools.has_module("fitz"):
        import fitz
        with fitz.open(info.path) as doc:
            if doc.page_count:
                return doc[0].get_pixmap(dpi=30).tobytes("png")
    return None


def default_target(info: MediaInfo) -> str | None:
    """Самый вероятный формат: в какой чаще всего переводят файлы этого типа."""
    match info.category:
        case Category.VIDEO:
            choice = "mkv" if info.ext in ("mp4", "m4v") else "mp4"
        case Category.AUDIO:
            choice = "m4a" if info.ext == "mp3" else "mp3"
        case Category.IMAGE:
            if info.animated:
                choice = "gif" if info.ext == "webp" else "webp"
            else:
                choice = "png" if info.ext == "jpg" else "jpg"
        case Category.DOCUMENT:
            family = DOC_FORMATS[info.ext].family if info.ext in DOC_FORMATS else None
            if info.ext == "pdf":
                choice = "docx"
            elif family == DocFamily.SHEET:
                choice = "pdf" if info.ext == "xlsx" else "xlsx"
            else:
                choice = "pdf"
        case _:
            choice = None
    available = [t for group in targets_for(info).values() for t in group]
    if choice in available:
        return choice
    return available[0] if available else None
