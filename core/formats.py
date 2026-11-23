"""Реестр форматов: что умеет каждый формат и какие кодеки допускает контейнер.

Отсюда берутся решения «перепаковать или перекодировать» и предупреждения
о том, что целевой формат чего-то не умеет хранить.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Category(str, Enum):
    VIDEO = "video"
    AUDIO = "audio"
    IMAGE = "image"
    DOCUMENT = "document"


# ---------------------------------------------------------------- видео / аудио

@dataclass(frozen=True)
class Container:
    """Медиаконтейнер FFmpeg."""
    ext: str
    name: str
    category: Category
    muxer: str                          # имя для ffmpeg -f
    video_codecs: frozenset[str] = frozenset()
    audio_codecs: frozenset[str] = frozenset()
    subtitle_codecs: frozenset[str] = frozenset()
    default_video: str | None = None    # кодек при перекодировании
    default_audio: str | None = None
    default_subtitle: str | None = None  # во что превращать текстовые субтитры
    multi_audio: bool = True            # несколько звуковых дорожек
    chapters: bool = False
    cover_art: bool = False             # обложка (attached picture)
    attachments: bool = False           # вложения (шрифты в MKV)
    any_codec: bool = False             # принимает почти всё (MKV)
    extra_args: tuple[str, ...] = ()


TEXT_SUBS = frozenset({"subrip", "ass", "ssa", "mov_text", "webvtt", "text"})
IMAGE_SUBS = frozenset({"hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "xsub"})
# Звук без потерь: при перекодировании в формат с потерями качество падает.
LOSSLESS_AUDIO = frozenset({"flac", "alac", "wavpack", "tta", "ape", "truehd", "mlp"}) | frozenset(
    c for c in ("pcm_s16le", "pcm_s24le", "pcm_s32le", "pcm_f32le", "pcm_s16be",
                "pcm_s24be", "pcm_u8", "pcm_f64le", "pcm_s32be", "pcm_f32be"))

_MP4_V = frozenset({"h264", "hevc", "av1", "mpeg4", "vp9", "mpeg2video", "mpeg1video"})
_MP4_A = frozenset({"aac", "mp3", "ac3", "eac3", "opus", "flac", "alac", "mp2"})
_MOV_A = (_MP4_A - {"flac", "opus"}) | frozenset({"pcm_s16le", "pcm_s24le", "pcm_s16be", "pcm_s24be", "pcm_f32le"})
_PCM_LE = frozenset({"pcm_s16le", "pcm_s24le", "pcm_s32le", "pcm_f32le", "pcm_u8", "pcm_f64le"})
_PCM_BE = frozenset({"pcm_s16be", "pcm_s24be", "pcm_s32be", "pcm_f32be"})

CONTAINERS: dict[str, Container] = {c.ext: c for c in [
    # --- видео
    Container("mp4", "MPEG-4", Category.VIDEO, "mp4", _MP4_V, _MP4_A, frozenset({"mov_text"}),
              "h264", "aac", "mov_text", chapters=True, cover_art=True,
              extra_args=("-movflags", "+faststart+use_metadata_tags")),
    Container("m4v", "MPEG-4 (Apple)", Category.VIDEO, "mp4", _MP4_V, _MP4_A, frozenset({"mov_text"}),
              "h264", "aac", "mov_text", chapters=True, cover_art=True,
              extra_args=("-movflags", "+faststart+use_metadata_tags")),
    Container("mov", "QuickTime", Category.VIDEO, "mov",
              _MP4_V | frozenset({"prores", "mjpeg", "dnxhd"}), _MOV_A, frozenset({"mov_text"}),
              "h264", "aac", "mov_text", chapters=True, cover_art=True,
              extra_args=("-movflags", "+faststart+use_metadata_tags")),
    Container("mkv", "Matroska", Category.VIDEO, "matroska", any_codec=True,
              default_video="h264", default_audio="aac", default_subtitle="subrip",
              chapters=True, cover_art=True, attachments=True),
    Container("webm", "WebM", Category.VIDEO, "webm",
              frozenset({"vp8", "vp9", "av1"}), frozenset({"vorbis", "opus"}), frozenset({"webvtt"}),
              "vp9", "opus", "webvtt", chapters=True),
    Container("avi", "AVI", Category.VIDEO, "avi",
              frozenset({"mpeg4", "h264", "mjpeg", "msmpeg4v3", "msmpeg4v2", "huffyuv", "ffv1", "rawvideo"}),
              frozenset({"mp3", "ac3", "pcm_s16le", "mp2", "aac"}),
              default_video="mpeg4", default_audio="mp3"),
    Container("wmv", "Windows Media Video", Category.VIDEO, "asf",
              frozenset({"wmv1", "wmv2", "wmv3", "vc1", "msmpeg4v3"}),
              frozenset({"wmav1", "wmav2", "wmapro", "mp3"}),
              default_video="wmv2", default_audio="wmav2"),
    Container("flv", "Flash Video", Category.VIDEO, "flv",
              frozenset({"h264", "flv1"}), frozenset({"aac", "mp3"}),
              default_video="h264", default_audio="aac", multi_audio=False),
    Container("mpg", "MPEG-PS", Category.VIDEO, "mpeg",
              frozenset({"mpeg2video", "mpeg1video"}), frozenset({"mp2", "ac3", "mp3", "pcm_dvd"}),
              default_video="mpeg2video", default_audio="mp2"),
    Container("ts", "MPEG-TS", Category.VIDEO, "mpegts",
              frozenset({"h264", "hevc", "mpeg2video", "av1"}), frozenset({"aac", "ac3", "eac3", "mp2", "mp3", "opus"}),
              frozenset({"dvb_subtitle"}), "h264", "aac"),
    Container("m2ts", "Blu-ray MPEG-TS", Category.VIDEO, "mpegts",
              frozenset({"h264", "hevc", "mpeg2video", "vc1"}),
              frozenset({"aac", "ac3", "eac3", "mp2", "truehd", "dts", "pcm_bluray"}),
              frozenset({"dvb_subtitle", "hdmv_pgs_subtitle"}), "h264", "ac3",
              extra_args=("-mpegts_m2ts_mode", "1")),
    Container("3gp", "3GPP", Category.VIDEO, "3gp",
              frozenset({"h264", "h263", "mpeg4"}), frozenset({"aac", "amr_nb", "amr_wb"}),
              frozenset({"mov_text"}), "h264", "aac", "mov_text"),
    Container("ogv", "Ogg Video", Category.VIDEO, "ogg",
              frozenset({"theora", "vp8"}), frozenset({"vorbis", "opus", "flac"}),
              default_video="theora", default_audio="vorbis", chapters=True),
    # --- аудио
    Container("mp3", "MP3", Category.AUDIO, "mp3", audio_codecs=frozenset({"mp3"}),
              default_audio="mp3", multi_audio=False, chapters=True, cover_art=True,
              extra_args=("-id3v2_version", "3")),
    Container("m4a", "MPEG-4 Audio", Category.AUDIO, "ipod", audio_codecs=frozenset({"aac", "alac"}),
              default_audio="aac", multi_audio=False, chapters=True, cover_art=True,
              extra_args=("-movflags", "+faststart+use_metadata_tags")),
    Container("aac", "AAC (ADTS)", Category.AUDIO, "adts", audio_codecs=frozenset({"aac"}),
              default_audio="aac", multi_audio=False),
    Container("wav", "WAV", Category.AUDIO, "wav", audio_codecs=_PCM_LE,
              default_audio="pcm_s16le", multi_audio=False),
    Container("flac", "FLAC", Category.AUDIO, "flac", audio_codecs=frozenset({"flac"}),
              default_audio="flac", multi_audio=False, cover_art=True),
    Container("ogg", "Ogg Vorbis", Category.AUDIO, "ogg", audio_codecs=frozenset({"vorbis", "opus", "flac"}),
              default_audio="vorbis", multi_audio=False, chapters=True),
    Container("opus", "Opus", Category.AUDIO, "opus", audio_codecs=frozenset({"opus"}),
              default_audio="opus", multi_audio=False, chapters=True),
    Container("wma", "Windows Media Audio", Category.AUDIO, "asf", audio_codecs=frozenset({"wmav1", "wmav2", "wmapro"}),
              default_audio="wmav2", multi_audio=False),
    Container("aiff", "AIFF", Category.AUDIO, "aiff", audio_codecs=_PCM_BE,
              default_audio="pcm_s16be", multi_audio=False, cover_art=True),
    Container("ac3", "Dolby Digital", Category.AUDIO, "ac3", audio_codecs=frozenset({"ac3"}),
              default_audio="ac3", multi_audio=False),
    Container("mka", "Matroska Audio", Category.AUDIO, "matroska", any_codec=True,
              default_audio="flac", chapters=True, cover_art=True, attachments=True),
]}

VIDEO_ALIASES = {"mpeg": "mpg", "m2t": "ts", "mts": "m2ts", "3g2": "3gp", "qt": "mov", "asf": "wmv",
                 "vob": "mpg", "divx": "avi", "f4v": "mp4"}
AUDIO_ALIASES = {"aif": "aiff", "oga": "ogg", "weba": "webm"}

# Анимированные изображения, которые FFmpeg умеет делать из видео.
ANIMATED_TARGETS = {"gif", "webp", "apng"}


# ---------------------------------------------------------------- изображения

@dataclass(frozen=True)
class ImageFormat:
    ext: str
    name: str
    pil_format: str | None        # имя для Image.save(format=...)
    alpha: bool = False
    animation: bool = False
    lossless: bool = True         # хранит без потерь (или умеет)
    lossy_only: bool = False      # только с потерями
    exif: bool = False
    icc: bool = False
    xmp: bool = False
    readable_only: bool = False   # можно только открыть (RAW, PSD)
    max_size: int | None = None
    palette_only: bool = False    # максимум 256 цветов
    multipage: bool = False
    needs: str | None = None      # нужная библиотека


IMAGE_FORMATS: dict[str, ImageFormat] = {f.ext: f for f in [
    ImageFormat("jpg", "JPEG", "JPEG", lossless=False, lossy_only=True, exif=True, icc=True, xmp=True),
    ImageFormat("png", "PNG", "PNG", alpha=True, animation=True, exif=True, icc=True, xmp=True),
    ImageFormat("webp", "WebP", "WEBP", alpha=True, animation=True, exif=True, icc=True, xmp=True),
    ImageFormat("avif", "AVIF", "AVIF", alpha=True, animation=True, exif=True, icc=True, xmp=True),
    ImageFormat("heic", "HEIC", "HEIF", alpha=True, exif=True, icc=True, xmp=True, needs="pillow_heif"),
    ImageFormat("gif", "GIF", "GIF", alpha=True, animation=True, palette_only=True),
    ImageFormat("bmp", "BMP", "BMP", alpha=True),
    ImageFormat("tiff", "TIFF", "TIFF", alpha=True, exif=True, icc=True, xmp=True, multipage=True),
    ImageFormat("ico", "Значок Windows", "ICO", alpha=True, max_size=256),
    ImageFormat("tga", "Targa", "TGA", alpha=True),
    ImageFormat("jp2", "JPEG 2000", "JPEG2000", alpha=True),
    ImageFormat("ppm", "Portable Pixmap", "PPM"),
    ImageFormat("psd", "Photoshop", None, readable_only=True),
    ImageFormat("raw", "RAW с камеры", None, readable_only=True),
]}

IMAGE_ALIASES = {"jpeg": "jpg", "jpe": "jpg", "jfif": "jpg", "tif": "tiff", "heif": "heic", "hif": "heic",
                 "j2k": "jp2", "jpf": "jp2", "pbm": "ppm", "pgm": "ppm", "pnm": "ppm", "dib": "bmp",
                 "apng": "png"}
RAW_EXTS = {"cr2", "cr3", "crw", "nef", "nrw", "arw", "srf", "sr2", "dng", "orf", "rw2", "raf", "pef",
            "srw", "x3f", "3fr", "erf", "kdc", "mrw", "iiq", "rwl"}


# ---------------------------------------------------------------- документы

class DocFamily(str, Enum):
    TEXT = "text"
    SHEET = "sheet"
    SLIDES = "slides"
    PDF = "pdf"


@dataclass(frozen=True)
class DocFormat:
    ext: str
    name: str
    family: DocFamily
    readable_only: bool = False


DOC_FORMATS: dict[str, DocFormat] = {f.ext: f for f in [
    DocFormat("docx", "Word", DocFamily.TEXT),
    DocFormat("doc", "Word 97-2003", DocFamily.TEXT),
    DocFormat("odt", "OpenDocument Text", DocFamily.TEXT),
    DocFormat("rtf", "Rich Text Format", DocFamily.TEXT),
    DocFormat("txt", "Обычный текст", DocFamily.TEXT),
    DocFormat("html", "Веб-страница", DocFamily.TEXT),
    DocFormat("md", "Markdown", DocFamily.TEXT),
    DocFormat("epub", "Электронная книга EPUB", DocFamily.TEXT),
    DocFormat("xlsx", "Excel", DocFamily.SHEET),
    DocFormat("xls", "Excel 97-2003", DocFamily.SHEET),
    DocFormat("ods", "OpenDocument Spreadsheet", DocFamily.SHEET),
    DocFormat("csv", "CSV", DocFamily.SHEET),
    DocFormat("pptx", "PowerPoint", DocFamily.SLIDES),
    DocFormat("ppt", "PowerPoint 97-2003", DocFamily.SLIDES),
    DocFormat("odp", "OpenDocument Presentation", DocFamily.SLIDES),
    DocFormat("pdf", "PDF", DocFamily.PDF),
]}
DOC_ALIASES = {"htm": "html", "markdown": "md", "text": "txt"}


# ---------------------------------------------------------------- общие функции

def normalize_ext(ext_or_path: str) -> str:
    """'Photo.JPEG' / '.jpeg' / 'jpeg' -> 'jpg'."""
    e = ext_or_path.rsplit(".", 1)[-1].lower() if "." in ext_or_path else ext_or_path.lower()
    for aliases in (VIDEO_ALIASES, AUDIO_ALIASES, IMAGE_ALIASES, DOC_ALIASES):
        if e in aliases:
            return aliases[e]
    if e in RAW_EXTS:
        return "raw"
    return e


def category_of_ext(ext: str) -> Category | None:
    ext = normalize_ext(ext)
    if ext in IMAGE_FORMATS or ext == "raw":
        return Category.IMAGE
    if ext in CONTAINERS:
        return CONTAINERS[ext].category
    if ext in DOC_FORMATS:
        return Category.DOCUMENT
    return None


def all_input_extensions() -> set[str]:
    """Все расширения, которые программа принимает (для фильтра в окне открытия)."""
    exts = set(CONTAINERS) | set(IMAGE_FORMATS) | set(DOC_FORMATS) | RAW_EXTS
    for aliases in (VIDEO_ALIASES, AUDIO_ALIASES, IMAGE_ALIASES, DOC_ALIASES):
        exts |= set(aliases)
    exts.discard("raw")
    return exts
