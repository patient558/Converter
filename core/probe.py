"""Анализ исходного файла: что внутри и какие у него свойства."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from . import tools
from .formats import (DOC_FORMATS, Category, DocFamily,
                      category_of_ext, normalize_ext)

HDR_TRANSFERS = {"smpte2084", "arib-std-b67"}


class ProbeError(RuntimeError):
    pass


@dataclass
class Stream:
    index: int
    kind: str                     # video / audio / subtitle / attachment / data
    codec: str
    attached_pic: bool = False    # обложка, а не настоящее видео
    width: int = 0
    height: int = 0
    fps: float = 0.0
    pix_fmt: str = ""
    bit_depth: int = 8
    color_transfer: str = ""
    color_primaries: str = ""
    color_space: str = ""
    sample_rate: int = 0
    channels: int = 0
    bit_rate: int = 0
    language: str = ""
    title: str = ""
    default: bool = False
    mimetype: str = ""            # для вложений

    @property
    def is_hdr(self) -> bool:
        return self.color_transfer in HDR_TRANSFERS


@dataclass
class MediaInfo:
    path: Path
    ext: str
    category: Category
    size: int = 0
    # видео / аудио
    duration: float = 0.0
    streams: list[Stream] = field(default_factory=list)
    chapters: int = 0
    tags: dict[str, str] = field(default_factory=dict)
    # изображения
    image_format: str = ""
    mode: str = ""
    width: int = 0
    height: int = 0
    frames: int = 1
    has_alpha: bool = False
    has_exif: bool = False
    has_icc: bool = False
    has_xmp: bool = False
    exif_orientation: int = 1
    # документы
    doc_family: DocFamily | None = None
    pages: int = 0

    # удобные выборки
    def of_kind(self, kind: str) -> list[Stream]:
        return [s for s in self.streams if s.kind == kind and not s.attached_pic]

    @property
    def video(self) -> list[Stream]:
        return self.of_kind("video")

    @property
    def audio(self) -> list[Stream]:
        return self.of_kind("audio")

    @property
    def subtitles(self) -> list[Stream]:
        return self.of_kind("subtitle")

    @property
    def attachments(self) -> list[Stream]:
        return self.of_kind("attachment")

    @property
    def cover(self) -> list[Stream]:
        return [s for s in self.streams if s.attached_pic]

    @property
    def animated(self) -> bool:
        return self.frames > 1


# ---------------------------------------------------------------- видео / аудио

def _fps(rate: str) -> float:
    try:
        num, den = rate.split("/")
        return float(num) / float(den) if float(den) else 0.0
    except (ValueError, ZeroDivisionError):
        return 0.0


def _bit_depth(s: dict) -> int:
    if s.get("bits_per_raw_sample", "").isdigit():
        return int(s["bits_per_raw_sample"])
    pf = s.get("pix_fmt", "")
    for depth in (16, 14, 12, 10):
        if f"p{depth}" in pf or f"{depth}le" in pf or f"{depth}be" in pf:
            return depth
    return 8


def ffprobe(path: Path) -> dict:
    exe = tools.require_tool("ffprobe")
    proc = tools.run([exe, "-v", "error", "-print_format", "json", "-show_format",
                      "-show_streams", "-show_chapters", path], timeout=120)
    if proc.returncode != 0:
        raise ProbeError(proc.stderr.strip() or "ffprobe не смог прочитать файл")
    return json.loads(proc.stdout or "{}")


def _probe_media(path: Path, info: MediaInfo) -> None:
    data = ffprobe(path)
    fmt = data.get("format", {})
    info.duration = float(fmt.get("duration") or 0)
    info.tags = {k.lower(): v for k, v in (fmt.get("tags") or {}).items()}
    info.chapters = len(data.get("chapters") or [])
    for s in data.get("streams", []):
        tags = {k.lower(): v for k, v in (s.get("tags") or {}).items()}
        disp = s.get("disposition") or {}
        info.streams.append(Stream(
            index=s["index"],
            kind=s.get("codec_type", "data"),
            codec=s.get("codec_name", "unknown"),
            attached_pic=bool(disp.get("attached_pic")),
            width=s.get("width", 0), height=s.get("height", 0),
            fps=_fps(s.get("avg_frame_rate") or s.get("r_frame_rate") or "0/1"),
            pix_fmt=s.get("pix_fmt", ""),
            bit_depth=(_bit_depth(s) if s.get("codec_type") == "video" else
                       int(s.get("bits_per_raw_sample") or s.get("bits_per_sample") or 0)),
            color_transfer=s.get("color_transfer", ""),
            color_primaries=s.get("color_primaries", ""),
            color_space=s.get("color_space", ""),
            sample_rate=int(s.get("sample_rate") or 0),
            channels=int(s.get("channels") or 0),
            bit_rate=int(s.get("bit_rate") or 0),
            language=tags.get("language", ""),
            title=tags.get("title", ""),
            default=bool(disp.get("default")),
            mimetype=tags.get("mimetype", ""),
        ))
    if not info.duration and info.video:
        # у некоторых файлов длительность есть только у потока
        for s in data.get("streams", []):
            if s.get("duration"):
                info.duration = max(info.duration, float(s["duration"]))
    if info.video:
        info.category = Category.VIDEO
        v = info.video[0]
        info.width, info.height = v.width, v.height
    elif info.audio:
        info.category = Category.AUDIO
    else:
        raise ProbeError("В файле нет ни видео, ни звука")


# ---------------------------------------------------------------- изображения

def _open_raw(path: Path):
    """Проявка RAW: библиотекой rawpy, а если её нет — программой dcraw_emu из LibRaw.

    Оба способа используют один и тот же движок LibRaw: баланс белого камеры,
    цвета sRGB, поворот кадра по данным камеры.
    """
    from PIL import Image
    if tools.has_module("rawpy"):
        import rawpy
        with rawpy.imread(str(path)) as raw:
            rgb = raw.postprocess(use_camera_wb=True, output_bps=8)
        return Image.fromarray(rgb)
    exe = tools.find_tool("dcraw_emu")
    if exe is None:
        raise tools.ToolMissing("rawpy или dcraw_emu (LibRaw)", "RAW-снимки с камер")
    import tempfile
    with tempfile.TemporaryDirectory(prefix="raw_") as tmp:
        out = Path(tmp) / "raw.tiff"
        proc = tools.run([exe, "-w", "-o", "1", "-T", "-Z", out, path], timeout=300)
        if proc.returncode != 0 or not out.is_file():
            raise ProbeError("LibRaw не смог проявить RAW-файл: " + (proc.stderr or proc.stdout).strip()[-300:])
        img = Image.open(out)
        img.load()                       # читаем в память, пока временный файл существует
        img = img.copy()
    return img


def open_image(path: Path):
    """Открывает изображение любым доступным способом. Для RAW возвращает Pillow-изображение."""
    tools.require_module("PIL")
    from PIL import Image
    ext = normalize_ext(path.name)
    if ext == "raw":
        return _open_raw(path)
    if ext == "heic" or tools.has_module("pillow_heif"):
        if tools.has_module("pillow_heif"):
            import pillow_heif
            pillow_heif.register_heif_opener()
        elif ext == "heic":
            tools.require_module("pillow_heif")
    return Image.open(path)


def _probe_image(path: Path, info: MediaInfo) -> None:
    img = open_image(path)
    try:
        info.image_format = img.format or ("RAW" if info.ext == "raw" else "")
        info.mode = img.mode
        info.width, info.height = img.size
        info.frames = getattr(img, "n_frames", 1)
        info.has_alpha = img.mode in ("RGBA", "LA", "PA", "RGBa", "La") or (
            img.mode == "P" and "transparency" in img.info)
        exif = img.info.get("exif") or (img.getexif() if hasattr(img, "getexif") else None)
        info.has_exif = bool(exif)
        if info.has_exif:
            try:
                info.exif_orientation = int(img.getexif().get(0x0112, 1))
            except Exception:
                pass
        info.has_icc = bool(img.info.get("icc_profile"))
        info.has_xmp = bool(img.info.get("xmp") or img.info.get("XML:com.adobe.xmp"))
        if info.ext == "raw":
            info.has_exif = True  # у RAW всегда есть EXIF, Pillow его просто не видит
    finally:
        img.close()


# ---------------------------------------------------------------- документы

def _probe_document(path: Path, info: MediaInfo) -> None:
    info.doc_family = DOC_FORMATS[info.ext].family
    if info.ext == "pdf" and tools.has_module("fitz"):
        import fitz
        with fitz.open(path) as doc:
            info.pages = doc.page_count


# ---------------------------------------------------------------- точка входа

def analyze(path: str | Path) -> MediaInfo:
    path = Path(path)
    if not path.is_file():
        raise ProbeError(f"Файл не найден: {path}")
    ext = normalize_ext(path.name)
    category = category_of_ext(ext)
    info = MediaInfo(path=path, ext=ext, category=category or Category.VIDEO, size=path.stat().st_size)

    if category == Category.IMAGE:
        _probe_image(path, info)
    elif category in (Category.VIDEO, Category.AUDIO):
        _probe_media(path, info)
    elif category == Category.DOCUMENT:
        _probe_document(path, info)
    else:
        # Неизвестное расширение: пробуем как медиа, затем как картинку.
        try:
            _probe_media(path, info)
        except (ProbeError, tools.ToolMissing):
            try:
                info.category = Category.IMAGE
                _probe_image(path, info)
            except Exception as exc:
                raise ProbeError(f"Неизвестный формат файла «{path.suffix}»") from exc
    return info
