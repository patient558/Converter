"""Изображения через Pillow: полное декодирование в пиксели и новое кодирование.

Метаданные (EXIF, цветовой профиль, XMP) переносятся в каждый формат, который
умеет их хранить; остальное дописывает ExifTool, если он установлен.
"""
from __future__ import annotations

import io
import threading
from pathlib import Path

from .. import metadata, tools
from ..formats import IMAGE_FORMATS, ImageFormat, normalize_ext
from ..notes import Cancelled, ConversionError, Notes
from ..options import Options
from ..probe import MediaInfo, analyze, open_image
from .ffrun import ProgressFn

LOSSY_SOURCES = {"jpg", "heic", "avif"}          # WebP проверяется отдельно
HIGH_DEPTH_MODES = {"I;16", "I;16B", "I;16L", "I", "F"}


def _src_is_lossy(info: MediaInfo, img=None) -> bool:
    if info.ext == "webp":
        # Pillow сообщает о сжатии без потерь только косвенно: у таких файлов чанк VP8L.
        try:
            with open(info.path, "rb") as f:
                return f.read(16)[12:16] != b"VP8L"
        except OSError:
            return True
    return info.ext in LOSSY_SOURCES


def _target_lossless(info: MediaInfo, fmt: ImageFormat, opts: Options) -> bool:
    if fmt.lossy_only:
        return False
    if fmt.ext in ("webp",):
        return opts.image_lossless if opts.image_lossless is not None else not _src_is_lossy(info)
    if fmt.ext in ("avif", "heic"):
        return bool(opts.image_lossless)
    return True


# ---------------------------------------------------------------- план (предупреждения)

def plan(info: MediaInfo, target: str, opts: Options) -> Notes:
    n = Notes()
    if target == "pdf":
        tools.require_module("fitz")
        n.info("Изображение будет помещено в PDF без перекодирования (JPEG) или без потерь (остальные).")
        if info.animated:
            n.warn(f"Анимация не сохраняется: каждый из {info.frames} кадров станет отдельной страницей.")
        return n
    fmt = ensure_writable(target)

    if info.ext == "raw":
        n.warn("RAW проявляется с балансом белого камеры в 8 бит на канал: "
               "тонкую цветокоррекцию лучше делать в RAW-редакторе.")
    lossless = _target_lossless(info, fmt, opts)
    src_lossy = _src_is_lossy(info)
    if info.ext == target and not opts.image_quality and not opts.width:
        n.info("Формат не меняется: изображение будет просто пересохранено.")
    elif src_lossy and lossless:
        n.info(f"Исходник сжат с потерями: в {fmt.name} качество останется прежним, "
               "но не улучшится, а файл, скорее всего, станет больше.")
    elif not lossless:
        q = opts.image_quality or (95 if target == "jpg" else 90)
        n.info(f"{fmt.name} сохраняется с потерями, качество {q} из 100.")

    if info.has_alpha and not fmt.alpha:
        n.warn(f"Прозрачность не поддерживается в {fmt.name}: прозрачные места станут белыми.")
    if info.animated and not fmt.animation and not fmt.multipage:
        n.danger(f"Анимация не поддерживается в {fmt.name}: сохранится только первый кадр "
                 f"из {info.frames}. Сохранить анимацию можно в GIF, WebP, PNG (APNG) или видео.")
    elif info.animated and fmt.multipage:
        n.info(f"Кадры анимации ({info.frames}) станут страницами TIFF.")
    if fmt.palette_only and info.mode not in ("P", "L", "1"):
        n.warn("GIF хранит максимум 256 цветов: на фото и градиентах появится зернистость.")
    if info.mode in HIGH_DEPTH_MODES and target not in ("png", "tiff"):
        n.warn(f"Глубина цвета 16 бит понизится до 8: {fmt.name} больше не умеет.")
    if info.mode == "CMYK" and target not in ("jpg", "tiff"):
        n.info("Цвета CMYK (полиграфия) будут преобразованы в RGB.")
    if fmt.max_size and max(info.width, info.height) > fmt.max_size:
        n.warn(f"{fmt.name} не больше {fmt.max_size}×{fmt.max_size}: изображение будет уменьшено.")

    lost = []
    if info.has_exif and not fmt.exif:
        lost.append("EXIF (дата съёмки, камера, геолокация)")
    if info.has_icc and not fmt.icc:
        lost.append("цветовой профиль")
    if info.has_xmp and not fmt.xmp:
        lost.append("XMP (подписи, рейтинг)")
    if lost:
        n.warn(f"{fmt.name} не умеет хранить: {', '.join(lost)}. Эти данные не сохранятся.")
        if info.exif_orientation not in (1, 0):
            n.info("Поворот из EXIF будет применён к самому изображению, чтобы оно не легло боком.")
    elif (info.has_exif or info.ext == "raw") and not tools.find_tool("exiftool"):
        n.info("EXIF, профиль и XMP переносятся. Для переноса IPTC и данных камеры установите ExifTool.")
    return n


def ensure_writable(target: str) -> ImageFormat:
    """Проверяет, что в этот формат можно сохранить прямо сейчас."""
    tools.require_module("PIL")
    fmt = IMAGE_FORMATS.get(target)
    if fmt is None or fmt.readable_only:
        raise ConversionError(f"Сохранять в {target.upper()} нельзя")
    if fmt.needs and not tools.has_module(fmt.needs):
        raise tools.ToolMissing(fmt.needs, fmt.name)
    if target == "avif" and not _pil_has("avif"):
        raise ConversionError("Эта версия Pillow собрана без AVIF. Обновите Pillow: pip install -U Pillow")
    return fmt


def _pil_has(feature: str) -> bool:
    from PIL import features
    try:
        return bool(features.check(feature))
    except ValueError:
        return False


# ---------------------------------------------------------------- подготовка кадров

def _flatten(img, background=(255, 255, 255)):
    from PIL import Image
    if img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, background)
        bg.paste(rgba, mask=rgba.getchannel("A"))
        return bg
    return img


def _to_rgb_from_cmyk(img, icc: bytes | None):
    """CMYK → RGB с учётом цветового профиля. Возвращает (картинка, новый профиль)."""
    from PIL import ImageCms
    if icc:
        try:
            srgb = ImageCms.createProfile("sRGB")
            out = ImageCms.profileToProfile(img, ImageCms.ImageCmsProfile(io.BytesIO(icc)), srgb,
                                            outputMode="RGB")
            return out, ImageCms.ImageCmsProfile(srgb).tobytes()
        except Exception:
            pass
    return img.convert("RGB"), None


def _prepare(img, fmt: ImageFormat, icc: bytes | None):
    """Приводит режим пикселей к тому, что формат умеет записать."""
    mode = img.mode
    if mode == "CMYK" and fmt.ext not in ("jpg", "tiff"):
        img, icc = _to_rgb_from_cmyk(img, icc)
        mode = img.mode
    if mode in HIGH_DEPTH_MODES and fmt.ext not in ("png", "tiff"):
        # 16 бит → 8 бит с правильным масштабированием
        img = img.point(lambda v: v / 256).convert("L") if mode.startswith("I;16") else img.convert("L")
        mode = "L"
    keep_alpha = fmt.alpha
    match fmt.ext:
        case "jpg":
            img = _flatten(img)
            if img.mode not in ("RGB", "L", "CMYK"):
                img = img.convert("RGB")
        case "ppm":
            img = _flatten(img)
            if img.mode not in ("RGB", "L", "1"):
                img = img.convert("RGB")
        case "gif":
            pass  # палитра строится при сохранении
        case "webp" | "avif" | "heic":
            if img.mode not in ("RGB", "RGBA"):
                has_a = img.mode in ("RGBA", "LA", "PA") or "transparency" in img.info
                img = img.convert("RGBA" if has_a and keep_alpha else "RGB")
        case "bmp" | "tga" | "ico":
            if img.mode not in ("RGB", "RGBA", "L", "P", "1"):
                has_a = img.mode in ("LA", "PA", "RGBa")
                img = img.convert("RGBA" if has_a else "RGB")
        case "jp2":
            if img.mode not in ("RGB", "RGBA", "L", "LA", "I;16"):
                img = img.convert("RGBA" if "A" in img.mode else "RGB")
        case "png":
            if img.mode == "CMYK":
                img, icc = _to_rgb_from_cmyk(img, icc)
            elif img.mode not in ("1", "L", "LA", "P", "RGB", "RGBA", "I", "I;16", "I;16B"):
                img = img.convert("RGBA")
    return img, icc


def _quantize(frame):
    from PIL import Image
    if frame.mode == "P":
        return frame
    if frame.mode in ("RGBA", "LA", "PA"):
        return frame.convert("RGBA").quantize(colors=255, method=Image.Quantize.FASTOCTREE,
                                              dither=Image.Dither.FLOYDSTEINBERG)
    return frame.convert("RGB").quantize(colors=256, method=Image.Quantize.MEDIANCUT,
                                         dither=Image.Dither.FLOYDSTEINBERG)


# ---------------------------------------------------------------- сохранение

def _save_params(fmt: ImageFormat, info: MediaInfo, opts: Options, exif: bytes | None,
                 icc: bytes | None, xmp: bytes | None, src_img) -> dict:
    p: dict = {}
    if fmt.exif and exif:
        p["exif"] = exif
    if fmt.icc and icc:
        p["icc_profile"] = icc
    if fmt.xmp and xmp:
        p["xmp"] = xmp
    lossless = _target_lossless(info, fmt, opts)
    match fmt.ext:
        case "jpg":
            p["quality"] = opts.image_quality or 95
            p["optimize"] = True
            # Тот же JPEG → сохраняем исходную субдискретизацию цвета, иначе — полная 4:4:4.
            p["subsampling"] = "keep" if (src_img is not None and getattr(src_img, "format", "") == "JPEG"
                                          and not opts.width and not opts.height) else 0
        case "png":
            p["compress_level"] = opts.png_compress
            if xmp:
                from PIL.PngImagePlugin import PngInfo
                pi = PngInfo()
                pi.add_itxt("XML:com.adobe.xmp", xmp.decode("utf-8", "replace") if isinstance(xmp, bytes) else xmp)
                p["pnginfo"] = pi
        case "webp":
            p["lossless"] = lossless
            p["quality"] = opts.image_quality or (100 if lossless else 90)
            p["method"] = 5
        case "avif":
            p["quality"] = 100 if lossless else (opts.image_quality or 90)
            if lossless:
                p["lossless"] = True
        case "heic":
            p["quality"] = -1 if lossless else (opts.image_quality or 90)
        case "tiff":
            p["compression"] = "tiff_lzw" if fmt.ext == "tiff" else None
        case "tga":
            p["compression"] = "tga_rle"
        case "jp2":
            p["irreversible"] = False   # JPEG 2000 без потерь
    return p


def _resize(img, opts: Options):
    from PIL import Image
    w, h = opts.width, opts.height
    if not w and not h:
        return img
    if w and not h:
        h = round(img.height * w / img.width)
    elif h and not w:
        w = round(img.width * h / img.height)
    return img.resize((w, h), Image.Resampling.LANCZOS)


def convert_file(src: Path, target: str, work_dir: Path, opts: Options, stem: str = "out",
                 info: MediaInfo | None = None, cancel: threading.Event | None = None) -> list[Path]:
    from PIL import Image, ImageOps, ImageSequence
    info = info or analyze(src)
    if target == "pdf":
        return [images_to_pdf([src], work_dir / f"{stem}.pdf")]
    fmt = IMAGE_FORMATS[target]
    if fmt.ext == "heic":
        tools.require_module("pillow_heif")
        import pillow_heif
        pillow_heif.register_heif_opener()

    src_img = open_image(src)
    try:
        exif = src_img.info.get("exif")
        if not exif:
            try:
                e = src_img.getexif()
                exif = e.tobytes() if len(e) else None
            except Exception:
                exif = None
        icc = src_img.info.get("icc_profile")
        xmp = src_img.info.get("xmp") or src_img.info.get("XML:com.adobe.xmp")
        if isinstance(xmp, str):
            xmp = xmp.encode("utf-8")

        # Если формат не хранит EXIF — применяем поворот к пикселям.
        # Pillow при чтении TIFF сам применяет поворот из EXIF, а rawpy — из RAW.
        # Тогда пиксели уже стоят ровно и в новом файле поворот надо обнулить.
        pre_rotated = info.ext == "raw" or (src_img.format == "TIFF" and info.exif_orientation not in (0, 1))
        if pre_rotated and exif:
            try:
                src_img.load()           # сначала пиксели: Pillow поворачивает TIFF по EXIF при загрузке
                e = Image.Exif()         # копия, чтобы не трогать EXIF самого исходника
                e.load(exif)
                e[0x0112] = 1
                exif = e.tobytes()
            except Exception:
                pass
        transpose = not fmt.exif and info.exif_orientation not in (0, 1) and not pre_rotated

        frames, durations = [], []
        animate = info.animated and (fmt.animation or fmt.multipage)
        seq = ImageSequence.Iterator(src_img) if animate else [src_img]
        for frame in seq:
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            durations.append(frame.info.get("duration", src_img.info.get("duration", 100)))
            f = frame.copy()
            if transpose:
                f = ImageOps.exif_transpose(f)
            f = _resize(f, opts)
            if fmt.max_size and max(f.size) > fmt.max_size:
                f.thumbnail((fmt.max_size, fmt.max_size), Image.Resampling.LANCZOS)
            f, new_icc = _prepare(f, fmt, icc)
            frames.append(f)
        if new_icc is not icc:
            icc = new_icc
        params = _save_params(fmt, info, opts, exif, icc, xmp, src_img)
        if transpose and "exif" in params:
            params.pop("exif")
    finally:
        src_img.close()

    if len(frames) > 1 and fmt.ext in ("png", "webp", "avif", "tiff"):
        # Кадры GIF с разными палитрами — в полноцвет, иначе APNG/WebP собираются с ошибками.
        frames = [f.convert("RGBA") if f.mode in ("P", "PA", "LA") else f for f in frames]
    if fmt.ext == "gif":
        frames = [_quantize(f) for f in frames]
        params["optimize"] = False
    if fmt.ext == "ico":
        size = max(frames[0].size)
        params["sizes"] = [(s, s) for s in (16, 24, 32, 48, 64, 128, 256) if s <= size] or [frames[0].size]

    out = work_dir / f"{stem}.{fmt.ext}"
    save_kwargs = dict(format=fmt.pil_format, **params)
    if len(frames) > 1:
        save_kwargs.update(save_all=True, append_images=frames[1:])
        if fmt.animation:
            save_kwargs.update(duration=durations, loop=0)
            if fmt.ext == "gif":
                save_kwargs["disposal"] = 2
    if fmt.ext == "tiff" and "exif" in save_kwargs and tools.find_tool("exiftool"):
        # libtiff не умеет записывать GPS-блок; ExifTool допишет все метаданные после сохранения.
        save_kwargs.pop("exif")
    try:
        frames[0].save(out, **save_kwargs)
    except Exception as exc:
        if fmt.ext == "tiff" and save_kwargs.get("compression"):
            # Встроенный писатель Pillow (без сжатия) сохраняет EXIF вместе с GPS.
            save_kwargs["compression"] = None
            try:
                frames[0].save(out, **save_kwargs)
            except Exception as exc2:
                raise ConversionError(f"Не удалось сохранить {fmt.name}", repr(exc2)) from exc2
        else:
            raise ConversionError(f"Не удалось сохранить {fmt.name}", repr(exc)) from exc

    # Дописываем IPTC, данные камеры и метаданные RAW через ExifTool.
    if fmt.exif and (info.has_exif or info.has_xmp or info.ext == "raw"):
        metadata.copy_metadata(src, out, fmt.ext,
                               reset_orientation=pre_rotated,
                               keep_icc=(info.mode != "CMYK" or fmt.ext in ("jpg", "tiff")))
    return [out]


def convert(info: MediaInfo, target: str, work_dir: Path, opts: Options,
            progress: ProgressFn | None = None, cancel: threading.Event | None = None) -> list[Path]:
    if progress:
        progress(None)
    files = convert_file(info.path, target, work_dir, opts, info=info, cancel=cancel)
    if progress:
        progress(1.0)
    return files


# ---------------------------------------------------------------- картинки → PDF

def images_to_pdf(paths: list[Path], out: Path) -> Path:
    """Складывает изображения в один PDF. JPEG вставляется как есть, без пережатия."""
    tools.require_module("fitz")
    import fitz
    from PIL import Image, ImageSequence
    doc = fitz.open()
    try:
        for path in paths:
            ext = normalize_ext(path.name)
            img = open_image(path)
            try:
                dpi = img.info.get("dpi", (96, 96))[0] or 96
                pages = []
                if ext == "jpg" and img.mode in ("RGB", "L", "CMYK") and \
                        img.getexif().get(0x0112, 1) in (0, 1):
                    pages.append((path.read_bytes(), img.size))
                else:
                    for frame in ImageSequence.Iterator(img):
                        f = frame.copy()
                        from PIL import ImageOps
                        f = ImageOps.exif_transpose(f)
                        if f.mode not in ("RGB", "RGBA", "L", "LA"):
                            f = f.convert("RGBA" if "transparency" in f.info or "A" in f.mode else "RGB")
                        buf = io.BytesIO()
                        f.save(buf, format="PNG")
                        pages.append((buf.getvalue(), f.size))
            finally:
                img.close()
            for data, (w, h) in pages:
                page = doc.new_page(width=w * 72 / dpi, height=h * 72 / dpi)
                page.insert_image(page.rect, stream=data)
        doc.save(out, garbage=3, deflate=True)
    finally:
        doc.close()
    return out
