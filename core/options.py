"""Необязательные настройки конвертации. Всё, что None, программа выбирает сама."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Options:
    # --- общий режим
    force_reencode: bool = False      # перекодировать, даже если можно перепаковать без потерь
    use_gpu: bool = True              # кодировать видео на видеокарте, если она это умеет

    # --- видео
    video_codec: str | None = None    # h264 / hevc / av1 / vp9 / ...
    video_crf: int | None = None      # качество: меньше = лучше (как CRF у x264, 0–51)
    video_quality: str | None = None  # проще, чем CRF: "high" / "medium" / "low" для любого кодека
    video_bitrate: str | None = None  # например "8M"; если задан, важнее качества
    width: int | None = None          # новый размер; если задана одна сторона, вторая по пропорции
    height: int | None = None
    fps: float | None = None
    encoder_preset: str | None = None  # скорость/сжатие: ultrafast … veryslow (для x264/x265)

    # --- звук
    audio_codec: str | None = None
    audio_bitrate: str | None = None  # например "192k"
    sample_rate: int | None = None
    channels: int | None = None

    # --- извлечение кадров из видео в картинки
    frame_time: float | None = None   # одна картинка с этой секунды
    frames_fps: float = 1.0           # иначе — по столько кадров в секунду

    # --- изображения
    image_quality: int | None = None  # 1–100 для JPG/WebP/AVIF/HEIC
    image_lossless: bool | None = None  # WebP/AVIF без потерь (по умолчанию — если исходник без потерь)
    png_compress: int = 9             # 0–9, на качество не влияет, только на размер и скорость

    # --- PDF
    dpi: int = 200                    # разрешение при PDF → картинки

    def video_changed(self) -> bool:
        """Пользователь попросил что-то, что невозможно без перекодирования видео."""
        return any(v is not None for v in (self.video_codec, self.video_crf, self.video_quality, self.video_bitrate,
                                            self.width, self.height, self.fps))

    def audio_changed(self) -> bool:
        return any(v is not None for v in (self.audio_codec, self.audio_bitrate,
                                            self.sample_rate, self.channels))
