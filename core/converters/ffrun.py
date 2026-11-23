"""Запуск FFmpeg с прогрессом и отменой."""
from __future__ import annotations

import subprocess
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path

from .. import tools
from ..notes import Cancelled, ConversionError

ProgressFn = Callable[[float | None], None]


def run_ffmpeg(args: list, duration: float, progress: ProgressFn | None,
               cancel: threading.Event | None) -> None:
    """args — всё после имени программы. Ошибку FFmpeg превращает в ConversionError."""
    exe = tools.require_tool("ffmpeg")
    cmd = [str(exe), "-hide_banner", "-nostdin", "-y", "-v", "error",
           "-progress", "pipe:1", "-nostats", *map(str, args)]
    # stderr пишем в файл, чтобы переполненный канал не повесил процесс.
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as err:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err, stdin=subprocess.DEVNULL,
                                creationflags=tools.NO_WINDOW, text=True, encoding="utf-8",
                                errors="replace")
        watcher = None
        if cancel is not None:
            def watch():
                while proc.poll() is None:
                    if cancel.wait(0.25):
                        proc.kill()
                        return
            watcher = threading.Thread(target=watch, daemon=True)
            watcher.start()
        assert proc.stdout is not None
        for line in proc.stdout:
            key, _, value = line.strip().partition("=")
            if progress and key == "out_time_us" and duration > 0:
                try:
                    progress(min(max(int(value) / 1e6 / duration, 0.0), 1.0))
                except ValueError:
                    pass
        code = proc.wait()
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        if code != 0:
            err.seek(0)
            text = err.read().strip()
            last = "\n".join(text.splitlines()[-15:])
            raise ConversionError("FFmpeg завершился с ошибкой", last)
    if progress:
        progress(1.0)


def is_odd(n: int) -> bool:
    return bool(n % 2)


def ensure_dir(p: Path) -> Path:
    p.mkdir(parents=True, exist_ok=True)
    return p
