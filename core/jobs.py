"""Очередь пакетной конвертации: параллельная работа, прогресс, пауза, отмена,
и разрешение конфликтов имён («заменить все / пропустить / переименовать»)."""
from __future__ import annotations

import itertools
import os
import threading
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from . import engine, tools
from .formats import Category
from .notes import Cancelled, ConversionError, Notes
from .options import Options
from .probe import MediaInfo, ProbeError, analyze


class Status(str, Enum):
    PENDING = "ожидает"
    RUNNING = "выполняется"
    DONE = "готово"
    FAILED = "ошибка"
    CANCELLED = "отменено"
    SKIPPED = "пропущено"


class ConflictPolicy(str, Enum):
    REPLACE = "заменить все"
    SKIP = "пропустить"
    RENAME = "переименовать"


_ids = itertools.count(1)


@dataclass(eq=False)
class Job:
    src: Path
    target: str
    dst: Path
    options: Options = field(default_factory=Options)
    id: int = field(default_factory=lambda: next(_ids))
    status: Status = Status.PENDING
    progress: float | None = 0.0      # None — длительность неизвестна (крутящийся индикатор)
    info: MediaInfo | None = None
    notes: Notes = field(default_factory=Notes)
    outputs: list[Path] = field(default_factory=list)
    error: str = ""
    details: str = ""
    cancel_event: threading.Event = field(default_factory=threading.Event)

    @property
    def finished(self) -> bool:
        return self.status in (Status.DONE, Status.FAILED, Status.CANCELLED, Status.SKIPPED)


# ---------------------------------------------------------------- подготовка пакета

def make_jobs(sources: list[Path], target: str, out_dir: Path, options: Options | None = None) -> list[Job]:
    """Задачи для пакета: все файлы → target в папку out_dir.

    Анализирует каждый файл и сразу собирает предупреждения. Совпадения имён
    внутри самого пакета (фото.jpg и фото.png → фото.webp) разводятся
    автоматически, совпадения с уже существующими файлами — см. find_conflicts.
    """
    ext = engine.output_extension(target)
    jobs, taken = [], set()
    for src in sources:
        dst = _unique(out_dir / f"{Path(src).stem}.{ext}", taken, check_disk=False)
        taken.add(dst.name.lower())
        job = Job(Path(src), target, dst, options or Options())
        prepare(job)
        jobs.append(job)
    return jobs


def prepare(job: Job) -> None:
    """Анализ файла и предупреждения. Невозможную конвертацию сразу помечает ошибкой."""
    try:
        job.info = analyze(job.src)
        job.notes = engine.check(job.info, job.target, job.options)
    except (ProbeError, ConversionError, tools.ToolMissing, RuntimeError) as exc:
        job.status = Status.FAILED
        job.error = str(exc)


def find_conflicts(jobs: list[Job]) -> list[Job]:
    """Задачи, чей результат перезапишет уже существующий файл."""
    return [j for j in jobs if j.status == Status.PENDING and j.dst.exists()]


def apply_conflict_policy(jobs: list[Job], policy: ConflictPolicy) -> None:
    taken = {j.dst.name.lower() for j in jobs}
    for job in find_conflicts(jobs):
        match policy:
            case ConflictPolicy.SKIP:
                job.status = Status.SKIPPED
            case ConflictPolicy.RENAME:
                taken.discard(job.dst.name.lower())
                job.dst = _unique(job.dst, taken, check_disk=True)
                taken.add(job.dst.name.lower())
            case ConflictPolicy.REPLACE:
                pass


def unique_path(path: Path, taken: set[str] | None = None, check_disk: bool = True) -> Path:
    """Свободное имя: фото.png → фото (1).png → фото (2).png …"""
    return _unique(path, taken or set(), check_disk)


def _unique(path: Path, taken: set[str], check_disk: bool) -> Path:
    """фото.png → фото (1).png → фото (2).png … — как это делает Проводник."""
    candidate = path
    n = 1
    while candidate.name.lower() in taken or (check_disk and candidate.exists()):
        candidate = path.with_name(f"{path.stem} ({n}){path.suffix}")
        n += 1
    return candidate


# ---------------------------------------------------------------- очередь

class JobQueue:
    """Выполняет задачи в фоне.

    Видео и аудио — в отдельном пуле с малым числом потоков: один FFmpeg и так
    загружает процессор или видеокарту целиком. Изображения — по числу ядер.
    Документы — по два: LibreOffice тяжёлый.
    on_update(job) вызывается из рабочих потоков при каждом изменении задачи;
    интерфейс должен передать его в главный поток сам (в Qt — через сигнал).
    """

    def __init__(self, on_update: Callable[[Job], None] | None = None,
                 media_workers: int = 2, image_workers: int | None = None, doc_workers: int = 2):
        self.on_update = on_update or (lambda job: None)
        cpu = os.cpu_count() or 4
        self._pools = {
            "media": ThreadPoolExecutor(media_workers, thread_name_prefix="media"),
            "image": ThreadPoolExecutor(image_workers or max(2, cpu - 1), thread_name_prefix="image"),
            "doc": ThreadPoolExecutor(doc_workers, thread_name_prefix="doc"),
        }
        self._running = threading.Event()
        self._running.set()
        self._futures: dict[int, Future] = {}
        self.jobs: list[Job] = []

    # --- управление
    def submit(self, job: Job) -> None:
        self.jobs.append(job)
        if job.finished:
            self.on_update(job)
            return
        self._futures[job.id] = self._pools[self._pool_for(job)].submit(self._run, job)

    def submit_all(self, jobs: list[Job]) -> None:
        for job in jobs:
            self.submit(job)

    def pause(self) -> None:
        """Новые задачи не начинаются; уже идущие доделываются."""
        self._running.clear()

    def resume(self) -> None:
        self._running.set()

    @property
    def paused(self) -> bool:
        return not self._running.is_set()

    def cancel(self, job: Job) -> None:
        job.cancel_event.set()
        if not job.finished and job.status == Status.PENDING:
            job.status = Status.CANCELLED
            self.on_update(job)

    def cancel_all(self) -> None:
        for job in self.jobs:
            self.cancel(job)
        self._running.set()

    def wait(self) -> None:
        for f in list(self._futures.values()):
            try:
                f.result()
            except Exception:
                pass

    def shutdown(self) -> None:
        self.cancel_all()
        for pool in self._pools.values():
            pool.shutdown(wait=True, cancel_futures=True)

    # --- выполнение
    @staticmethod
    def _pool_for(job: Job) -> str:
        info = job.info
        if info is None:
            return "image"
        if info.category in (Category.VIDEO, Category.AUDIO) or job.target in ("mp4", "webm", "mkv", "mov", "avi"):
            return "media"
        if info.category == Category.DOCUMENT:
            return "doc"
        return "image"

    def _run(self, job: Job) -> None:
        while not self._running.wait(0.3):
            if job.cancel_event.is_set():
                break
        if job.cancel_event.is_set() or job.finished:
            if job.status == Status.PENDING:
                job.status = Status.CANCELLED
                self.on_update(job)
            return
        job.status = Status.RUNNING
        job.progress = 0.0
        self.on_update(job)

        def progress(value: float | None) -> None:
            job.progress = value
            self.on_update(job)

        try:
            job.outputs = engine.convert(job.info, job.target, job.dst, job.options, progress, job.cancel_event)
            job.status = Status.DONE
            job.progress = 1.0
        except Cancelled:
            job.status = Status.CANCELLED
        except tools.ToolMissing as exc:
            job.status, job.error = Status.FAILED, str(exc)
        except ConversionError as exc:
            job.status, job.error, job.details = Status.FAILED, str(exc), exc.details
        except Exception as exc:          # чтобы одна сломанная задача не роняла очередь
            job.status, job.error, job.details = Status.FAILED, "Непредвиденная ошибка", repr(exc)
        self.on_update(job)
