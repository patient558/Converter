"""Проверка ядра из командной строки, пока нет интерфейса.

Примеры:
  python run_cli.py status                       что установлено, есть ли видеокарта
  python run_cli.py info видео.mkv               что внутри файла и куда его можно сконвертировать
  python run_cli.py check видео.mkv mp4          какие будут предупреждения
  python run_cli.py convert видео.mkv -o видео.mp4
  python run_cli.py convert *.jpg --to webp --outdir готово --on-conflict rename
  python run_cli.py convert видео.mp4 -o кадр.jpg --frame-time 12.5
"""
from __future__ import annotations

import argparse
import glob
import sys
import time
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from core import (ConflictPolicy, JobQueue, Options, Status, analyze, apply_conflict_policy,
                  components_status, find_conflicts, make_jobs, target_name, targets_for,
                  unavailable_reason)
from core import hwaccel


def cmd_status(_):
    for name, value in components_status().items():
        print(f"  {name:12} {value or '— не найден'}")
    try:
        gpu = sorted(hwaccel.working_gpu_encoders(refresh=True))
        print(f"\n  Видеокарта:  {hwaccel.gpu_vendor() or 'не найдена, кодирование на процессоре'}")
        if gpu:
            print(f"  Кодировщики: {', '.join(gpu)}")
    except Exception as exc:
        print(f"\n  Видеокарта:  проверить не удалось ({exc})")


def cmd_info(a):
    info = analyze(a.file)
    print(f"{info.path.name}: {info.category.value}, {info.size / 1e6:.1f} МБ")
    if info.duration:
        print(f"  длительность {info.duration:.1f} с, глав: {info.chapters}")
    for s in info.streams:
        extra = (f"{s.width}×{s.height} {s.fps:.3g} к/с {s.bit_depth} бит{' HDR' if s.is_hdr else ''}"
                 if s.kind == "video" else f"{s.channels} кан. {s.sample_rate} Гц" if s.kind == "audio" else "")
        tag = " [обложка]" if s.attached_pic else ""
        print(f"  #{s.index} {s.kind:9} {s.codec:12} {extra} {s.language}{tag}")
    if info.mode:
        print(f"  {info.image_format} {info.width}×{info.height} {info.mode}, кадров: {info.frames}, "
              f"EXIF: {info.has_exif}, ICC: {info.has_icc}, XMP: {info.has_xmp}")
    if info.doc_family:
        print(f"  документ: {info.doc_family.value}{f', страниц: {info.pages}' if info.pages else ''}")
    print("\nМожно сконвертировать в:")
    for group, targets in targets_for(info).items():
        parts = []
        for t in targets:
            reason = unavailable_reason(info, t)
            parts.append(t if reason is None else f"({t})")
        print(f"  {group}: {' '.join(parts)}")
    print("  (в скобках — недоступно: не установлен нужный компонент или нельзя в принципе)")


def _options(a) -> Options:
    return Options(force_reencode=a.force, use_gpu=not a.no_gpu, video_codec=a.vcodec, video_crf=a.crf,
                   video_bitrate=a.vbitrate, width=a.width, height=a.height, fps=a.fps,
                   audio_codec=a.acodec, audio_bitrate=a.abitrate, frame_time=a.frame_time,
                   frames_fps=a.frames_fps, image_quality=a.quality, dpi=a.dpi,
                   image_lossless=True if a.lossless else None)


def cmd_check(a):
    from core import check
    info = analyze(a.file)
    for note in check(info, a.target, _options(a)):
        print(note)


def cmd_convert(a):
    files = [Path(p) for pattern in a.files for p in (glob.glob(pattern) or [pattern])]
    opts = _options(a)
    if a.output:
        if len(files) != 1:
            sys.exit("-o можно указать только для одного файла; для нескольких используйте --to и --outdir")
        out = Path(a.output)
        target = a.to or out.suffix.lstrip(".").lower()
        if target == "png" and a.apng:
            target = "apng"
        jobs = make_jobs(files, target, out.parent, opts)
        jobs[0].dst = out
    else:
        if not a.to:
            sys.exit("Укажите -o файл или --to формат")
        jobs = make_jobs(files, a.to, Path(a.outdir or "."), opts)

    for job in jobs:
        print(f"\n{job.src.name} → {job.dst.name} ({target_name(job.target)})")
        if job.status == Status.FAILED:
            print(f"  ⛔ {job.error}")
        for note in job.notes:
            print(f"  {note}")

    conflicts = find_conflicts(jobs)
    if conflicts:
        policy = (ConflictPolicy[a.on_conflict.upper()] if a.on_conflict
                  else ConflictPolicy.REPLACE if a.yes else None)
        if policy is None:
            print(f"\nУже существуют: {', '.join(j.dst.name for j in conflicts)}")
            answer = input("Заменить все (з) / пропустить (п) / переименовать (р)? ").strip().lower()[:1]
            policy = {"з": ConflictPolicy.REPLACE, "п": ConflictPolicy.SKIP}.get(answer, ConflictPolicy.RENAME)
        apply_conflict_policy(jobs, policy)

    if not a.yes and any(j.notes.problems() for j in jobs if j.status == Status.PENDING):
        if input("\nЕсть предупреждения. Продолжить? [д/н] ").strip().lower()[:1] not in ("д", "y"):
            return

    last_print = [0.0]

    def on_update(job):
        now = time.monotonic()
        if job.finished or now - last_print[0] > 1:
            last_print[0] = now
            pct = "…" if job.progress is None else f"{job.progress * 100:5.1f}%"
            print(f"  [{job.status.value}] {job.src.name} {pct if not job.finished else ''}"
                  f"{' — ' + job.error if job.error else ''}", flush=True)
            if job.details and a.verbose:
                print("    " + job.details.replace("\n", "\n    "))

    queue = JobQueue(on_update)
    started = time.monotonic()
    queue.submit_all(jobs)
    try:
        queue.wait()
    except KeyboardInterrupt:
        queue.cancel_all()
        queue.wait()
    queue.shutdown()
    print(f"\nГотово за {time.monotonic() - started:.1f} с:")
    for job in jobs:
        if job.outputs:
            shown = job.outputs[0].name + (f" … и ещё {len(job.outputs) - 1}" if len(job.outputs) > 1 else "")
            print(f"  ✓ {shown}")
        elif job.status != Status.DONE:
            print(f"  ✗ {job.src.name}: {job.status.value} {job.error}")


def main():
    p = argparse.ArgumentParser(description="Конвертер — проверка ядра")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status").set_defaults(func=cmd_status)
    s = sub.add_parser("info")
    s.add_argument("file")
    s.set_defaults(func=cmd_info)

    def add_opts(s):
        g = s.add_argument_group("необязательные настройки")
        g.add_argument("--force", action="store_true", help="перекодировать, даже если можно скопировать")
        g.add_argument("--no-gpu", action="store_true", help="не использовать видеокарту")
        g.add_argument("--vcodec", help="h264 / hevc / av1 / vp9 …")
        g.add_argument("--crf", type=int, help="качество видео, меньше = лучше")
        g.add_argument("--vbitrate", help="битрейт видео, например 8M")
        g.add_argument("--width", type=int)
        g.add_argument("--height", type=int)
        g.add_argument("--fps", type=float)
        g.add_argument("--acodec")
        g.add_argument("--abitrate", help="например 192k")
        g.add_argument("--frame-time", type=float, help="взять один кадр с этой секунды")
        g.add_argument("--frames-fps", type=float, default=1.0)
        g.add_argument("--quality", type=int, help="качество JPG/WebP/AVIF/HEIC 1–100")
        g.add_argument("--lossless", action="store_true", help="WebP/AVIF/HEIC без потерь")
        g.add_argument("--dpi", type=int, default=200)

    s = sub.add_parser("check")
    s.add_argument("file")
    s.add_argument("target")
    add_opts(s)
    s.set_defaults(func=cmd_check)

    s = sub.add_parser("convert")
    s.add_argument("files", nargs="+")
    s.add_argument("-o", "--output")
    s.add_argument("--to")
    s.add_argument("--outdir")
    s.add_argument("--apng", action="store_true", help="видео → анимированный PNG")
    s.add_argument("--on-conflict", choices=["replace", "skip", "rename"])
    s.add_argument("-y", "--yes", action="store_true", help="не спрашивать про предупреждения")
    s.add_argument("-v", "--verbose", action="store_true")
    add_opts(s)
    s.set_defaults(func=cmd_convert)

    a = p.parse_args()
    from core import ConversionError, ToolMissing
    from core.probe import ProbeError
    try:
        a.func(a)
    except (ToolMissing, ProbeError, ConversionError) as exc:
        sys.exit(f"⛔ {exc}")


if __name__ == "__main__":
    main()
