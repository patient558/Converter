"""Предупреждения и пояснения, которые показываются пользователю перед конвертацией."""
from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum


class Level(IntEnum):
    INFO = 0      # просто сведения: «видео будет скопировано без потерь»
    WARN = 1      # что-то изменится: «прозрачный фон станет белым»
    DANGER = 2    # заметная потеря: «звуковые дорожки будут удалены»


@dataclass(frozen=True)
class Note:
    level: Level
    text: str

    def __str__(self) -> str:
        mark = {Level.INFO: "•", Level.WARN: "⚠", Level.DANGER: "⛔"}[self.level]
        return f"{mark} {self.text}"


class Notes(list):
    """Список заметок с короткими методами добавления."""

    def info(self, text: str) -> None:
        self.append(Note(Level.INFO, text))

    def warn(self, text: str) -> None:
        self.append(Note(Level.WARN, text))

    def danger(self, text: str) -> None:
        self.append(Note(Level.DANGER, text))

    @property
    def max_level(self) -> Level | None:
        return max((n.level for n in self), default=None)

    def problems(self) -> list[Note]:
        return [n for n in self if n.level >= Level.WARN]


class ConversionError(RuntimeError):
    """Конвертация не удалась; текст понятен пользователю, details — для отчёта."""

    def __init__(self, message: str, details: str = ""):
        super().__init__(message)
        self.details = details


class Cancelled(RuntimeError):
    pass
