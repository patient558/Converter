"""Единая точка входа ядра: какие форматы доступны, предупреждения, конвертация."""
from __future__ import annotations

import shutil
import threading
import uuid
from pathlib import Path

from . import tools
from .converters import document, image, media
from .converters.ffrun import ProgressFn
from .formats import CONTAINERS, DOC_FORMATS, IMAGE_FORMATS, Category
from .notes import ConversionError, Notes
from .options import Options
from .probe import MediaInfo, analyze

VIDEO_FRAME_TARGETS = ["jpg", "png", "bmp", "tiff", "avif", "heic", "jp2", "tga", "ppm"]
ANIMATION_VIDEO_TARGETS = ["mp4", "webm", "mkv", "mov", "avi"]

# Подписи групп для интерфейса
GROUP_VIDEO = "Видео"
GROUP_AUDIO = "Звук"
GROUP_ANIMATION = "Анимация"
GROUP_IMAGE = "Изображения"
GROUP_FRAMES = "Кадры из видео"
GROUP_DOCUMENT = "Документы"
GROUP_PAGES = "Страницы в картинки"


def output_extension(target: str) -> str:
    """Расширение файла для цели: «apng» сохраняется как .png."""
    return {"apng": "png"}.get(target, target)


def target_name(target: str) -> str:
    if target == "apng":
        return "Анимированный PNG"
    if target in CONTAINERS:
        return CONTAINERS[target].name
    if target in IMAGE_FORMATS:
        return IMAGE_FORMATS[target].name
    if target in DOC_FORMATS:
        return DOC_FORMATS[target].name
    return target.upper()


def targets_for(info: MediaInfo) -> dict[str, list[str]]:
    """Все форматы, в которые можно превратить файл, по группам (без учёта установленных программ)."""
    writable_images = [e for e, f in IMAGE_FORMATS.items() if not f.readable_only]
    groups: dict[str, list[str]] = {}
    match info.category:
        case Category.VIDEO:
            groups[GROUP_VIDEO] = [e for e, c in CONTAINERS.items() if c.category == Category.VIDEO]
            if info.audio:
                groups[GROUP_AUDIO] = [e for e, c in CONTAINERS.items() if c.category == Category.AUDIO]
            groups[GROUP_ANIMATION] = ["gif", "webp", "apng"]
            groups[GROUP_FRAMES] = VIDEO_FRAME_TARGETS
        case Category.AUDIO:
            groups[GROUP_AUDIO] = [e for e, c in CONTAINERS.items() if c.category == Category.AUDIO]
        case Category.IMAGE:
            groups[GROUP_IMAGE] = writable_images
            groups[GROUP_DOCUMENT] = ["pdf"]
            if info.animated and info.ext in ("gif", "png"):
                groups[GROUP_VIDEO] = ANIMATION_VIDEO_TARGETS
        case Category.DOCUMENT:
            docs = [e for e in DOC_FORMATS if e != info.ext
                    and document.find_route(info.ext, e, only_available=False) is not None]
            groups[GROUP_DOCUMENT] = docs
            if document.find_route(info.ext, "pdf", only_available=False) is not None or info.ext == "pdf":
                groups[GROUP_PAGES] = ["png", "jpg", "webp", "tiff"]
    # Сам в себя конвертировать имеет смысл только с настройками — оставляем, но в конце списка.
    return groups


def _module_for(info: MediaInfo, target: str):
    if info.category in (Category.VIDEO, Category.AUDIO):
        return media
    if info.category == Category.IMAGE:
        if target in CONTAINERS or (info.animated and target == "apng"):
            return media
        return image
    if info.category == Category.DOCUMENT:
        return document
    raise ConversionError("Неизвестный тип файла")


def check(info: MediaInfo, target: str, opts: Options | None = None) -> Notes:
    """Предупреждения до начала конвертации. Бросает исключение, если конвертация невозможна."""
    opts = opts or Options()
    mod = _module_for(info, target)
    if mod is media:
        return media.plan(info, target, opts).notes
    return mod.plan(info, target, opts)


def unavailable_reason(info: MediaInfo, target: str) -> str | None:
    """Почему цель сейчас недоступна (нет компонента и т.п.) — для серых пунктов меню."""
    try:
        check(info, target)
        return None
    except (ConversionError, tools.ToolMissing, RuntimeError) as exc:
        return str(exc)


def convert(info: MediaInfo, target: str, dst: Path, opts: Options | None = None,
            progress: ProgressFn | None = None, cancel: threading.Event | None = None) -> list[Path]:
    """Конвертирует и атомарно кладёт результат на место.

    dst — путь, выбранный пользователем в окне «Сохранить». Если результатов
    несколько (кадры видео, страницы PDF), они получат имена «имя_001.png»…
    Исходный файл не изменяется никогда; пока конвертация не завершилась,
    результат лежит во временной папке рядом с dst.
    """
    opts = opts or Options()
    dst = Path(dst)
    if dst.resolve() == info.path.resolve():
        raise ConversionError("Нельзя сохранить результат поверх исходного файла — выберите другое имя.")
    dst.parent.mkdir(parents=True, exist_ok=True)
    work = dst.parent / f"~convert-{uuid.uuid4().hex[:8]}.tmp"
    work.mkdir()
    try:
        mod = _module_for(info, target)
        if mod is document:
            outputs = document.convert(info, target, work, opts, progress, cancel, final_stem=dst.stem)
            is_pages = target in IMAGE_FORMATS
            files, companions = (outputs, []) if is_pages else (outputs[:1], outputs[1:])
        else:
            files = mod.convert(info, target, work, opts, progress, cancel)
            companions = []
        return _publish(files, companions, dst)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _publish(files: list[Path], companions: list[Path], dst: Path) -> list[Path]:
    if len(files) == 1:
        final = [dst]
    else:
        width = max(3, len(str(len(files))))
        final = [dst.with_name(f"{dst.stem}_{i:0{width}d}{dst.suffix}") for i in range(1, len(files) + 1)]
    for src, target in zip(files, final):
        _replace(src, target)
    for c in companions:          # картинки рядом с HTML/Markdown — имена не трогаем, на них ссылки
        _replace(c, dst.parent / c.name)
    return final


def _replace(src: Path, target: Path) -> None:
    if target.is_dir() and src.is_dir():
        shutil.rmtree(target)
    try:
        src.replace(target)          # атомарно в пределах одного диска
    except OSError:
        if src.is_dir():
            shutil.copytree(src, target, dirs_exist_ok=True)
        else:
            shutil.copy2(src, target)


__all__ = ["analyze", "check", "convert", "targets_for", "target_name", "output_extension",
           "unavailable_reason", "Options"]
