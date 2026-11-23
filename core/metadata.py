"""Полный перенос метаданных изображений через ExifTool.

Pillow сам переносит EXIF, цветовой профиль и XMP. ExifTool дополнительно
переносит то, чего Pillow не знает: IPTC (подписи, ключевые слова, авторство),
служебные данные камер и метаданные из RAW-файлов.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from . import tools

# Форматы, в которые ExifTool умеет записывать метаданные.
EXIFTOOL_WRITABLE = {"jpg", "png", "webp", "tiff", "heic", "avif", "jp2"}


def copy_metadata(src: Path, dst: Path, target: str, *, reset_orientation: bool = False,
                  keep_icc: bool = True) -> bool:
    """Копирует все метаданные src в dst. Возвращает False, если ExifTool не установлен или не справился."""
    exe = tools.find_tool("exiftool")
    if exe is None or target not in EXIFTOOL_WRITABLE:
        return False
    lines = ["-charset", "filename=utf8", "-m", "-q", "-q", "-overwrite_original",
             "-TagsFromFile", str(src), "-all:all", "-unsafe"]
    if not keep_icc:
        lines.append("--ICC_Profile:all")
    if reset_orientation:
        lines.append("-Orientation#=1")
    lines.append(str(dst))
    # Список аргументов через файл в UTF-8 — так ExifTool на Windows правильно
    # понимает пути с русскими буквами.
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".args", delete=False) as f:
        f.write("\n".join(lines) + "\n")
        argfile = Path(f.name)
    try:
        proc = tools.run([exe, "-@", argfile], timeout=120)
        return proc.returncode == 0
    except Exception:
        return False
    finally:
        argfile.unlink(missing_ok=True)
