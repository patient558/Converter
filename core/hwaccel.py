"""Определение видеокарты, которая реально умеет кодировать видео.

Наличие кодировщика в сборке FFmpeg ничего не гарантирует: h264_nvenc есть в
любой полной сборке, но без видеокарты NVIDIA он не работает. Поэтому каждый
кодировщик проверяется пробным кодированием 0,1 секунды. Результат кэшируется
и пересчитывается при смене FFmpeg или драйвера (по кнопке «Проверить заново»).
"""
from __future__ import annotations

import json
import threading
from functools import cache

from . import tools

GPU_ENCODERS = {
    "h264": ["h264_nvenc", "h264_qsv", "h264_amf"],
    "hevc": ["hevc_nvenc", "hevc_qsv", "hevc_amf"],
    "av1": ["av1_nvenc", "av1_qsv", "av1_amf"],
    "vp9": ["vp9_qsv"],
}
CPU_ENCODERS = {
    "h264": ["libx264", "libopenh264"],
    "hevc": ["libx265"],
    "av1": ["libsvtav1", "libaom-av1"],
    "vp9": ["libvpx-vp9"],
    "vp8": ["libvpx"],
    "theora": ["libtheora"],
    "mpeg4": ["mpeg4"],
    "mpeg2video": ["mpeg2video"],
    "mpeg1video": ["mpeg1video"],
    "wmv2": ["wmv2"],
    "wmv1": ["wmv1"],
    "flv1": ["flv"],
    "h263": ["h263"],
    "prores": ["prores_ks", "prores"],
    "mjpeg": ["mjpeg"],
    # звук
    "aac": ["aac"],
    "mp3": ["libmp3lame"],
    "opus": ["libopus", "opus"],
    "vorbis": ["libvorbis", "vorbis"],
    "flac": ["flac"],
    "alac": ["alac"],
    "ac3": ["ac3"],
    "eac3": ["eac3"],
    "mp2": ["mp2"],
    "wmav2": ["wmav2"],
    "wmav1": ["wmav1"],
    "amr_nb": ["libopencore_amrnb"],
    # субтитры
    "mov_text": ["mov_text"],
    "subrip": ["srt"],
    "webvtt": ["webvtt"],
    "ass": ["ass"],
}
# PCM-кодировщики называются так же, как кодеки.
for _pcm in ("pcm_s16le", "pcm_s24le", "pcm_s32le", "pcm_f32le", "pcm_u8", "pcm_f64le",
             "pcm_s16be", "pcm_s24be", "pcm_s32be", "pcm_f32be"):
    CPU_ENCODERS[_pcm] = [_pcm]

_lock = threading.Lock()


@cache
def available_encoders() -> frozenset[str]:
    """Кодировщики, вкомпилированные в FFmpeg."""
    proc = tools.run([tools.require_tool("ffmpeg"), "-hide_banner", "-encoders"], timeout=30)
    names = set()
    for line in proc.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2 and len(parts[0]) == 6 and parts[0][0] in "VAS":
            names.add(parts[1])
    return frozenset(names)


def _test_encoder(encoder: str) -> bool:
    ffmpeg = tools.require_tool("ffmpeg")
    pix = "nv12" if encoder.endswith(("_qsv", "_amf", "_nvenc")) else "yuv420p"
    try:
        proc = tools.run([ffmpeg, "-hide_banner", "-v", "error", "-f", "lavfi",
                          "-i", "color=c=black:s=256x256:r=25:d=0.2", "-pix_fmt", pix,
                          "-c:v", encoder, "-frames:v", "5", "-f", "null", "-"], timeout=30)
    except Exception:
        return False
    return proc.returncode == 0


def _cache_file():
    return tools.data_dir() / "gpu_encoders.json"


def _ffmpeg_fingerprint() -> str:
    exe = tools.require_tool("ffmpeg")
    st = exe.stat()
    return f"{exe}|{st.st_size}|{int(st.st_mtime)}"


_working: set[str] | None = None


def working_gpu_encoders(refresh: bool = False) -> set[str]:
    """Аппаратные кодировщики, прошедшие пробное кодирование на этом компьютере."""
    global _working
    with _lock:
        if _working is not None and not refresh:
            return _working
        fingerprint = _ffmpeg_fingerprint()
        if not refresh:
            try:
                cached = json.loads(_cache_file().read_text(encoding="utf-8"))
                if cached.get("ffmpeg") == fingerprint:
                    _working = set(cached["encoders"])
                    return _working
            except (OSError, ValueError, KeyError):
                pass
        compiled = available_encoders()
        candidates = [e for encs in GPU_ENCODERS.values() for e in encs if e in compiled]
        _working = {e for e in candidates if _test_encoder(e)}
        try:
            _cache_file().write_text(json.dumps({"ffmpeg": fingerprint, "encoders": sorted(_working)}),
                                     encoding="utf-8")
        except OSError:
            pass
        return _working


def gpu_vendor() -> str | None:
    enc = " ".join(working_gpu_encoders())
    for key, name in (("nvenc", "NVIDIA NVENC"), ("qsv", "Intel Quick Sync"), ("amf", "AMD AMF")):
        if key in enc:
            return name
    return None


def pick_encoder(codec: str, use_gpu: bool) -> tuple[str, bool]:
    """Лучший доступный кодировщик для кодека. Возвращает (имя, аппаратный ли)."""
    compiled = available_encoders()
    if use_gpu:
        working = working_gpu_encoders()
        for enc in GPU_ENCODERS.get(codec, []):
            if enc in working:
                return enc, True
    for enc in CPU_ENCODERS.get(codec, [codec]):
        if enc in compiled:
            return enc, False
    raise RuntimeError(f"В этой сборке FFmpeg нет кодировщика для «{codec}»")


def cpu_encoder(codec: str) -> str:
    return pick_encoder(codec, use_gpu=False)[0]


def can_encode(codec: str) -> bool:
    try:
        pick_encoder(codec, use_gpu=False)
        return True
    except (RuntimeError, tools.ToolMissing):
        return False
