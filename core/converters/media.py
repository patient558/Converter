"""Видео и аудио через FFmpeg.

Главный принцип — «наиболее результативно»: каждый поток (видео, звук,
субтитры) копируется как есть, если целевой контейнер его принимает, и
перекодируется только тогда, когда без этого нельзя или пользователь сам
этого попросил. Так конвертация быстрее и без лишних потерь качества.

План строится один раз и используется дважды: без запуска — чтобы показать
предупреждения, и при запуске — чтобы собрать команду FFmpeg.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field, replace
from pathlib import Path

from .. import hwaccel
from ..formats import (ANIMATED_TARGETS, CONTAINERS, IMAGE_FORMATS, IMAGE_SUBS, LOSSLESS_AUDIO,
                       TEXT_SUBS, Category, Container)
from ..notes import ConversionError, Notes
from ..options import Options
from ..probe import MediaInfo, Stream, _probe_media
from .ffrun import ProgressFn, run_ffmpeg

# Картинки, которые FFmpeg пишет сам при извлечении кадров; остальные — через модуль изображений.
FFMPEG_FRAME_FORMATS = {"jpg": "mjpeg", "png": "png", "bmp": "bmp", "tiff": "tiff", "webp": "libwebp",
                        "ppm": "ppm"}
STANDARD_MPEG_FPS = [23.976, 24.0, 25.0, 29.97, 30.0, 50.0, 59.94, 60.0]
MAX_CHANNELS = {"mp3": 2, "wmav2": 2, "wmav1": 2, "mp2": 2, "amr_nb": 1, "vorbis": 8, "ac3": 6, "eac3": 6}
LIMITED_METADATA = {"avi", "mpg", "ts", "m2ts", "flv", "3gp", "aac", "ac3"}
LOSSY_VIDEO_CODECS_8BIT = {"h264", "mpeg4", "mpeg2video", "mpeg1video", "wmv2", "wmv1", "flv1", "h263",
                           "theora", "vp8", "mjpeg"}


@dataclass
class MediaPlan:
    args: list = field(default_factory=list)
    notes: Notes = field(default_factory=Notes)
    duration: float = 0.0
    uses_gpu: bool = False
    has_data_streams: bool = False
    frames_post_format: str | None = None   # кадры дальше конвертирует модуль изображений
    multi_output: bool = False


# ---------------------------------------------------------------- вспомогательное

def _k(bitrate: int) -> str:
    return f"{max(bitrate // 1000, 8)}k"


def _scale_filter(src_w: int, src_h: int, opts: Options, notes: Notes) -> str | None:
    w, h = opts.width, opts.height
    for name, v in (("ширина", w), ("высота", h)):
        if v and v % 2:
            notes.info(f"{name.capitalize()} {v} округлена до {v + 1}: видеокодекам нужно чётное значение.")
    if w and h:
        return f"scale={w + w % 2}:{h + h % 2}:flags=lanczos"
    if w:
        return f"scale={w + w % 2}:-2:flags=lanczos"
    if h:
        return f"scale=-2:{h + h % 2}:flags=lanczos"
    if src_w % 2 or src_h % 2:
        notes.info(f"Размер {src_w}×{src_h} нечётный — край в 1 пиксель будет обрезан (требование кодеков).")
        return "scale=trunc(iw/2)*2:trunc(ih/2)*2"
    return None


def _video_quality(enc: str, opts: Options) -> list[str]:
    crf = opts.video_crf
    offset = {"high": 0, "medium": 5, "low": 10}.get(opts.video_quality or "high", 0)

    def q(default: int) -> int:
        """Значение качества: заданное вручную или стандартное для кодировщика со сдвигом пресета."""
        return crf if crf is not None else default + offset
    if opts.video_bitrate:
        args = ["-b:v", opts.video_bitrate]
        if enc in ("libvpx-vp9", "libvpx", "libaom-av1"):
            args += ["-crf", str(q(31))]
        return args
    preset = opts.encoder_preset
    if enc == "libx264":
        return ["-crf", str(q(18)), "-preset", preset or "medium"]
    if enc == "libx265":
        return ["-crf", str(q(20)), "-preset", preset or "medium",
                "-x265-params", "log-level=error"]
    if enc == "libsvtav1":
        return ["-crf", str(q(28)), "-preset", "8"]
    if enc == "libaom-av1":
        return ["-crf", str(q(28)), "-b:v", "0", "-cpu-used", "6", "-row-mt", "1"]
    if enc == "libvpx-vp9":
        return ["-crf", str(q(31)), "-b:v", "0", "-row-mt", "1",
                "-deadline", "good", "-cpu-used", "2"]
    if enc == "libvpx":
        return ["-crf", str(q(8)), "-b:v", "20M", "-deadline", "good", "-cpu-used", "2"]
    if enc.endswith("_nvenc"):
        return ["-preset", "p5", "-rc", "vbr", "-cq", str(q(21)), "-b:v", "0"]
    if enc.endswith("_qsv"):
        return ["-global_quality", str(q(21))]
    if enc.endswith("_amf"):
        v = q(20)
        return ["-rc", "cqp", "-qp_i", str(v), "-qp_p", str(v + 2)]
    if enc == "libtheora":
        return ["-q:v", "8"]
    if enc.startswith("prores"):
        return ["-profile:v", "3"]
    if enc == "libopenh264":
        return ["-b:v", "8M"]
    # mpeg4, mpeg2video, wmv2, flv, mjpeg …: шкала квантайзера, 2 — очень высокое качество
    return ["-q:v", "2"]


def _with_spec(args: list[str], spec: str) -> list[str]:
    """['-crf','18'] -> ['-crf:v:0','18'] — чтобы настройки касались только нужного потока."""
    out = []
    for a in args:
        out.append(f"{a}:{spec}" if a.startswith("-") and ":" not in a else a)
    return out


def _pick_video_codec(s: Stream, cont: Container, opts: Options) -> str:
    if opts.video_codec:
        return opts.video_codec
    # Если исходный кодек подходит контейнеру — остаёмся на нём (меньше сюрпризов).
    if (cont.any_codec or s.codec in cont.video_codecs) and hwaccel.can_encode(s.codec):
        return s.codec
    return cont.default_video or "h264"


def _pix_fmt(codec: str, enc: str, hw: bool, ten_bit: bool) -> str:
    if codec == "prores":
        return "yuv422p10le"
    if codec == "mjpeg":
        return "yuvj420p"
    if hw:
        return "p010le" if ten_bit else "nv12"
    return "yuv420p10le" if ten_bit else "yuv420p"


def _encode_video(s: Stream, i: int, cont: Container, opts: Options, notes: Notes, allow_gpu: bool,
                  reason: str) -> tuple[list[str], bool]:
    codec = _pick_video_codec(s, cont, opts)
    enc, hw = hwaccel.pick_encoder(codec, allow_gpu and opts.use_gpu)
    ten_bit = s.bit_depth > 8 and codec in ("hevc", "av1", "vp9", "prores")
    if s.bit_depth > 8 and not ten_bit:
        notes.warn(f"Глубина цвета понизится с {s.bit_depth} до 8 бит: {codec.upper()} "
                   "в этом формате бывает только 8-битным.")
    if s.is_hdr and not ten_bit:
        notes.warn("Видео в HDR, а выбранный кодек его не поддерживает: на обычном экране "
                   "цвета будут выглядеть блёкло. Для HDR выберите HEVC, AV1 или VP9.")
    spec = f"v:{i}"
    args = [f"-c:{spec}", enc, *_with_spec(_video_quality(enc, opts), spec),
            f"-pix_fmt:{spec}", _pix_fmt(codec, enc, hw, ten_bit)]
    if ten_bit and s.is_hdr:
        for opt, val in (("-color_primaries", s.color_primaries), ("-color_trc", s.color_transfer),
                         ("-colorspace", s.color_space)):
            if val:
                args += [f"{opt}:{spec}", val]
    filters = []
    if f := _scale_filter(s.width, s.height, opts, notes):
        filters.append(f)
    fps = opts.fps
    if codec in ("mpeg2video", "mpeg1video") and not fps and s.fps:
        nearest = min(STANDARD_MPEG_FPS, key=lambda x: abs(x - s.fps))
        if abs(nearest - s.fps) > 0.01:
            fps = nearest
            notes.info(f"Частота кадров {s.fps:.3g} изменена на {nearest:g}: MPEG-2 допускает только стандартные.")
    if fps:
        filters.append(f"fps={fps}")
    if filters:
        args += [f"-filter:{spec}", ",".join(filters)]
    if codec == "hevc" and cont.ext in ("mp4", "m4v", "mov"):
        args += [f"-tag:{spec}", "hvc1"]
    if codec == "mpeg4" and cont.ext == "avi":
        args += [f"-tag:{spec}", "XVID"]
    where = f"на видеокарте ({enc})" if hw else f"на процессоре ({enc})"
    notes.info(f"Видео: перекодируется в {codec.upper()} {where} — {reason}.")
    return args, hw


def _audio_bitrate(s: Stream, codec: str, opts: Options) -> list[str]:
    if opts.audio_bitrate:
        return ["-b:a", opts.audio_bitrate]
    lossless_src = s.codec in LOSSLESS_AUDIO
    src = s.bit_rate
    ch = opts.channels or s.channels or 2

    def clamp(lo, hi, default):
        return _k(min(max(src, lo), hi) if (src and not lossless_src) else default)

    match codec:
        case "aac":
            return ["-b:a", clamp(128_000, 320_000 if ch <= 2 else 640_000, 256_000 if ch <= 2 else 512_000)]
        case "mp3":
            return ["-b:a", clamp(128_000, 320_000, 320_000)]
        case "opus":
            return ["-b:a", clamp(96_000, 256_000 if ch <= 2 else 512_000, 192_000 if ch <= 2 else 384_000)]
        case "vorbis":
            return ["-q:a", "8" if lossless_src else "6"]
        case "ac3" | "eac3":
            return ["-b:a", "448k" if ch > 2 else "224k"]
        case "wmav2" | "wmav1":
            return ["-b:a", clamp(128_000, 192_000, 192_000)]
        case "mp2":
            return ["-b:a", "256k"]
        case "amr_nb":
            return ["-b:a", "12.2k"]
    return []


def _pick_audio_codec(s: Stream, cont: Container, opts: Options) -> str:
    if opts.audio_codec:
        return opts.audio_codec
    lossless_src = s.codec in LOSSLESS_AUDIO
    depth = s.bit_depth or 16
    if cont.ext == "wav":
        return "pcm_s24le" if depth > 16 else "pcm_s16le"
    if cont.ext == "aiff":
        return "pcm_s24be" if depth > 16 else "pcm_s16be"
    if cont.ext == "m4a" and lossless_src:
        return "alac"           # из звука без потерь в M4A — тоже без потерь
    if cont.ext == "ogg" and lossless_src:
        return "flac"
    if (cont.any_codec or s.codec in cont.audio_codecs) and hwaccel.can_encode(s.codec):
        return s.codec
    return cont.default_audio or "aac"


def _encode_audio(s: Stream, i: int, cont: Container, opts: Options, notes: Notes, reason: str) -> list[str]:
    codec = _pick_audio_codec(s, cont, opts)
    enc = hwaccel.cpu_encoder(codec)
    spec = f"a:{i}"
    args = [f"-c:{spec}", enc, *_with_spec(_audio_bitrate(s, codec, opts), spec)]
    max_ch = MAX_CHANNELS.get(codec)
    ch = opts.channels
    if max_ch and (ch or s.channels) > max_ch:
        notes.warn(f"Звук: {s.channels} канал(ов) будут сведены в {max_ch} — {codec.upper()} больше не поддерживает.")
        ch = max_ch
    if ch:
        args += [f"-ac:{spec}", str(ch)]
    if opts.sample_rate:
        args += [f"-ar:{spec}", str(opts.sample_rate)]
    lossy_target = codec not in LOSSLESS_AUDIO
    if s.codec in LOSSLESS_AUDIO and lossy_target:
        notes.warn(f"Звук без потерь ({s.codec.upper()}) будет сжат с потерями в {codec.upper()}.")
    elif s.codec not in LOSSLESS_AUDIO and not lossy_target:
        notes.info(f"Звук с потерями ({s.codec.upper()}) сохраняется в формат без потерь {codec.upper()}: "
                   "файл станет больше, а качество останется прежним.")
    notes.info(f"Звук: перекодируется {s.codec.upper()} → {codec.upper()} — {reason}.")
    return args


# ---------------------------------------------------------------- планы

def _plan_container(info: MediaInfo, cont: Container, opts: Options, allow_gpu: bool,
                    include_data: bool) -> MediaPlan:
    p = MediaPlan(duration=info.duration)
    n = p.notes
    maps: list[str] = []
    codec_args: list[str] = []
    vi = ai = si = 0
    audio_only = cont.category == Category.AUDIO

    # --- видео
    if not audio_only:
        for s in info.video:
            maps += ["-map", f"0:{s.index}"]
            fits = cont.any_codec or s.codec in cont.video_codecs
            if fits and not opts.force_reencode and not opts.video_changed():
                codec_args += [f"-c:v:{vi}", "copy"]
                if s.codec == "hevc" and cont.ext in ("mp4", "m4v", "mov"):
                    codec_args += [f"-tag:v:{vi}", "hvc1"]
                if s.codec in ("h264", "hevc") and cont.ext == "avi":
                    codec_args += [f"-bsf:v:{vi}", f"{s.codec}_mp4toannexb"]
                n.info(f"Видео: {s.codec.upper()} копируется без перекодирования — быстро и без потерь.")
            else:
                reason = ("так выбрано в настройках" if (opts.force_reencode or opts.video_changed())
                          else f"{cont.name} не принимает {s.codec.upper()}")
                args, hw = _encode_video(s, vi, cont, opts, n, allow_gpu, reason)
                codec_args += args
                p.uses_gpu |= hw
            vi += 1
    elif info.video:
        n.warn("Изображение видео не сохраняется: выбран звуковой формат.")

    # --- звук
    audio = info.audio
    if audio and not cont.multi_audio and len(audio) > 1:
        chosen = next((s for s in audio if s.default), audio[0])
        dropped = [s for s in audio if s is not chosen]
        names = ", ".join(s.language or s.title or f"№{audio.index(s) + 1}" for s in dropped)
        n.danger(f"{cont.name} хранит только одну звуковую дорожку. Будет сохранена основная, "
                 f"остальные ({len(dropped)}: {names}) — удалены. Сохранить все можно в MKV.")
        audio = [chosen]
    for s in audio:
        maps += ["-map", f"0:{s.index}"]
        fits = cont.any_codec or s.codec in cont.audio_codecs
        if fits and not opts.force_reencode and not opts.audio_changed():
            codec_args += [f"-c:a:{ai}", "copy"]
            n.info(f"Звук: {s.codec.upper()} копируется без перекодирования.")
            if cont.ext == "ogg" and s.codec == "flac":
                n.info("В OGG будет FLAC без потерь. Если нужен классический Vorbis, "
                       "выберите кодек vorbis в настройках.")
        else:
            reason = ("так выбрано в настройках" if (opts.force_reencode or opts.audio_changed())
                      else f"{cont.name} не принимает {s.codec.upper()}")
            codec_args += _encode_audio(s, ai, cont, opts, n, reason)
        ai += 1
    if not info.audio and audio_only:
        raise ConversionError("В файле нет звука — нечего сохранять в аудиоформат.")

    # --- субтитры
    for s in info.subtitles:
        if audio_only and not cont.any_codec:
            n.warn("Субтитры не сохраняются: в звуковом формате их негде хранить.")
            break
        if cont.any_codec or s.codec in cont.subtitle_codecs:
            maps += ["-map", f"0:{s.index}"]
            codec_args += [f"-c:s:{si}", "copy"]
            si += 1
        elif s.codec in TEXT_SUBS and cont.default_subtitle:
            maps += ["-map", f"0:{s.index}"]
            codec_args += [f"-c:s:{si}", hwaccel.cpu_encoder(cont.default_subtitle)]
            if s.codec in ("ass", "ssa"):
                n.warn("Оформление субтитров ASS (шрифты, цвета, позиции) будет потеряно — "
                       f"{cont.name} хранит только простой текст.")
            si += 1
        else:
            kind = "графические" if s.codec in IMAGE_SUBS else s.codec
            n.danger(f"Субтитры ({kind}{', ' + s.language if s.language else ''}) будут удалены: "
                     f"{cont.name} их не поддерживает. Сохранить их можно в MKV.")

    # --- обложка
    for s in info.cover:
        if cont.cover_art:
            maps += ["-map", f"0:{s.index}"]
            codec_args += [f"-c:v:{vi}", "copy", f"-disposition:v:{vi}", "attached_pic"]
            vi += 1
        else:
            n.warn(f"Обложка не сохраняется: {cont.name} её не поддерживает.")

    # --- вложения (шрифты MKV) и служебные данные (таймкод, телеметрия GoPro)
    for s in info.attachments:
        if cont.attachments:
            maps += ["-map", f"0:{s.index}"]
        else:
            n.warn(f"Вложение «{s.title or s.mimetype or 'файл'}» (обычно шрифт для субтитров) не сохраняется.")
    if cont.attachments and info.attachments:
        codec_args += ["-c:t", "copy"]
    data = info.of_kind("data")
    if data:
        p.has_data_streams = True
        if include_data and cont.ext in ("mov", "mp4", "m4v", "mkv"):
            for s in data:
                maps += ["-map", f"0:{s.index}"]
            codec_args += ["-c:d", "copy", "-copy_unknown"]
        else:
            n.warn("Служебные данные (таймкод, телеметрия камеры и т.п.) не переносятся: "
                   f"{cont.name} не может их хранить.")

    # --- главы и метаданные
    if cont.ext in LIMITED_METADATA and (info.tags.keys() - {"encoder", "major_brand", "minor_version",
                                                             "compatible_brands"}
                                         or any(st.language for st in info.streams)):
        n.warn(f"{cont.name} хранит мало метаданных: название, язык дорожек и другие теги "
               "могут не сохраниться.")
    chapters = ["-map_chapters", "0"] if cont.chapters else ["-map_chapters", "-1"]
    if info.chapters and not cont.chapters:
        n.warn(f"Главы ({info.chapters}) не сохраняются: {cont.name} их не поддерживает.")

    meta = ["-map_metadata", "0"]
    if cont.muxer in ("ogg", "opus"):
        # В Ogg теги хранятся у дорожки, а не у файла — копируем общие теги в звуковую дорожку.
        meta += ["-map_metadata:s:a", "0:g"]
    p.args = [*maps, *meta, *chapters, *codec_args, *cont.extra_args,
              "-max_muxing_queue_size", "4096", "-f", cont.muxer]
    return p


def _plan_animation(info: MediaInfo, target: str, opts: Options) -> MediaPlan:
    p = MediaPlan(duration=info.duration)
    n = p.notes
    v = info.video[0]
    if info.audio:
        n.warn("Звук будет удалён: анимированные картинки не умеют его хранить.")
    if len(info.video) > 1:
        n.warn("Используется только первая видеодорожка.")
    filters = []
    if opts.width or opts.height:
        filters.append(_scale_filter(v.width, v.height, opts, Notes()))
    fps = opts.fps
    if target == "gif" and not fps and v.fps > 50:
        fps = 50
        n.info("Частота кадров снижена до 50: GIF не умеет быстрее.")
    if fps:
        filters.append(f"fps={fps}")
    pre = ",".join(filters) or "null"
    if target == "gif":
        n.warn("GIF хранит максимум 256 цветов на кадр: возможны полосы на градиентах. "
               "Файл будет заметно больше видео. WebP даёт лучшее качество при меньшем размере.")
        graph = (f"[0:v:0]{pre},split[a][b];[a]palettegen=stats_mode=diff[p];"
                 f"[b][p]paletteuse=dither=sierra2_4a[out]")
        p.args = ["-filter_complex", graph, "-map", "[out]", "-loop", "0", "-f", "gif"]
    elif target == "webp":
        lossless = "1" if opts.image_lossless else "0"
        p.args = ["-map", "0:v:0", "-filter:v", pre, "-c:v", "libwebp_anim", "-lossless", lossless,
                  "-q:v", str(opts.image_quality or 90), "-compression_level", "4", "-loop", "0", "-f", "webp"]
    else:  # apng
        p.args = ["-map", "0:v:0", "-filter:v", pre, "-c:v", "apng", "-plays", "0", "-f", "apng"]
    p.args = ["-map_metadata", "-1", *p.args]
    if v.bit_depth > 8 or v.is_hdr:
        n.warn("Глубина цвета и HDR не сохраняются: анимированные картинки 8-битные.")
    return p


def _plan_frames(info: MediaInfo, target: str, opts: Options) -> MediaPlan:
    p = MediaPlan(duration=info.duration)
    n = p.notes
    direct = target in FFMPEG_FRAME_FORMATS
    fmt = target if direct else "png"
    if not direct:
        p.frames_post_format = target
        from . import image
        image.ensure_writable(target)
    v = info.video[0]
    codec = FFMPEG_FRAME_FORMATS[fmt]
    quality = {"mjpeg": ["-q:v", "2", "-pix_fmt", "yuvj444p"],
               "libwebp": ["-q:v", str(opts.image_quality or 95)]}.get(codec, [])
    if opts.frame_time is not None:
        if info.duration and opts.frame_time > info.duration:
            raise ConversionError(f"Видео короче {opts.frame_time:g} с.")
        p.args = ["-map", "0:v:0", "-frames:v", "1", "-c:v", codec, *quality, "-update", "1", "-f", "image2"]
        n.info(f"Будет сохранён один кадр с {opts.frame_time:g} с.")
    else:
        count = int(info.duration * opts.frames_fps) or 1
        p.multi_output = True
        p.args = ["-map", "0:v:0", "-filter:v", f"fps={opts.frames_fps}", "-c:v", codec, *quality,
                  "-f", "image2"]
        level = n.warn if count > 300 else n.info
        level(f"Будет сохранено около {count} картинок ({opts.frames_fps:g} кадр/с). "
              "Чтобы взять один кадр, укажите секунду в настройках.")
    if opts.width or opts.height:
        f = _scale_filter(v.width, v.height, opts, Notes())
        if "-filter:v" in p.args:
            idx = p.args.index("-filter:v")
            p.args[idx + 1] = f + "," + p.args[idx + 1]
        else:
            p.args = ["-filter:v", f, *p.args]
    if v.is_hdr:
        n.warn("Кадры из HDR-видео будут выглядеть блёкло: картинки сохраняются в SDR.")
    return p


def plan(info: MediaInfo, target: str, opts: Options, *, allow_gpu: bool = True,
         include_data: bool = True) -> MediaPlan:
    """Решает, что и как будет сделано. Ничего не запускает, кроме проверки видеокарты."""
    if info.category == Category.IMAGE:
        # Анимированный GIF/APNG → видео: FFmpeg читает такие файлы сам.
        if not info.animated:
            raise ConversionError("Неподвижное изображение нельзя превратить в видео.")
        media = MediaInfo(path=info.path, ext=info.ext, category=Category.VIDEO, size=info.size)
        try:
            _probe_media(info.path, media)
        except Exception as exc:
            raise ConversionError(f"FFmpeg не умеет читать анимированный {info.ext.upper()}") from exc
        info = media

    if target in CONTAINERS:
        cont = CONTAINERS[target]
        if cont.category == Category.VIDEO and not info.video:
            raise ConversionError("В файле нет видео — нечего сохранять в видеоформат.")
        return _plan_container(info, cont, opts, allow_gpu, include_data)
    if not info.video:
        raise ConversionError("В файле нет видео — картинки сделать не из чего.")
    if target in ANIMATED_TARGETS:
        return _plan_animation(info, target, opts)
    if target in IMAGE_FORMATS and not IMAGE_FORMATS[target].readable_only:
        return _plan_frames(info, target, opts)
    raise ConversionError(f"Видео нельзя сохранить в формат {target.upper()}")


def convert(info: MediaInfo, target: str, work_dir: Path, opts: Options,
            progress: ProgressFn | None = None, cancel: threading.Event | None = None) -> list[Path]:
    """Выполняет конвертацию; результаты кладёт в work_dir и возвращает их по порядку."""
    attempts = [dict(allow_gpu=True, include_data=True)]
    last_error: ConversionError | None = None
    while attempts:
        kw = attempts.pop(0)
        p = plan(info, target, opts, **kw)
        ext = p.frames_post_format and "png" or ("png" if target == "apng" else target)
        if p.multi_output:
            out = work_dir / f"frame_%06d.{ext}"
        else:
            out = work_dir / f"out.{ext}"
        pre_input = ["-ss", str(opts.frame_time)] if (opts.frame_time is not None and
                                                     target not in CONTAINERS and target not in ANIMATED_TARGETS) else []
        try:
            run_ffmpeg([*pre_input, "-i", info.path, *p.args, out], p.duration, progress, cancel)
            break
        except ConversionError as exc:
            last_error = exc
            for f in work_dir.iterdir():
                f.unlink(missing_ok=True)
            # Запасные варианты: без видеокарты, затем без служебных данных.
            if p.uses_gpu and kw["allow_gpu"]:
                attempts.append(dict(allow_gpu=False, include_data=kw["include_data"]))
            elif p.has_data_streams and kw["include_data"]:
                attempts.append(dict(allow_gpu=kw["allow_gpu"], include_data=False))
            elif not opts.force_reencode and "copy" in p.args:
                # Редкий случай: поток формально подходит контейнеру, но скопировать не вышло.
                opts = replace(opts, force_reencode=True)
                attempts.append(dict(allow_gpu=kw["allow_gpu"], include_data=kw["include_data"]))
    else:
        raise last_error or ConversionError("Не удалось выполнить конвертацию")

    files = sorted(work_dir.iterdir())
    if not files:
        raise ConversionError("FFmpeg не создал ни одного файла")
    if p.frames_post_format:
        from . import image
        converted = []
        for f in files:
            converted += image.convert_file(f, p.frames_post_format, work_dir, opts, stem=f.stem + "_c")
            f.unlink()
        files = converted
    return files
