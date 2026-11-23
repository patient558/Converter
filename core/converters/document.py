"""Документы, таблицы, презентации и PDF.

Прямого конвертера «всё во всё» не существует, поэтому строится маршрут
через несколько шагов (например Markdown → DOCX → PDF) по графу доступных
инструментов: LibreOffice, Pandoc, PyMuPDF, pdf2docx. Выбирается самый
короткий и качественный путь из тех, что установлены.
"""
from __future__ import annotations

import heapq
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .. import tools
from ..formats import DOC_FORMATS, IMAGE_FORMATS, DocFamily
from ..notes import Cancelled, ConversionError, Notes
from ..options import Options
from ..probe import MediaInfo
from .ffrun import ProgressFn

# ---------------------------------------------------------------- граф маршрутов

LO_TEXT_IN = ["docx", "doc", "odt", "rtf", "txt", "html"]
LO_TEXT_OUT = ["docx", "doc", "odt", "rtf", "txt", "pdf", "epub", "html"]
LO_SHEET = ["xlsx", "xls", "ods", "csv"]
LO_SLIDES = ["pptx", "ppt", "odp"]
PANDOC_IN = ["docx", "odt", "html", "epub", "md"]
PANDOC_OUT = ["docx", "odt", "html", "epub", "md", "rtf", "txt"]

LO_FILTERS = {
    "pdf": "pdf", "docx": 'docx:MS Word 2007 XML', "doc": 'doc:MS Word 97', "odt": "odt",
    "rtf": 'rtf:Rich Text Format', "txt": 'txt:Text (encoded):UTF8', "html": 'html:HTML (StarWriter)',
    "epub": "epub", "xlsx": 'xlsx:Calc MS Excel 2007 XML', "xls": 'xls:MS Excel 97', "ods": "ods",
    "csv": 'csv:Text - txt - csv (StarCalc):44,34,76,1', "pptx": 'pptx:Impress MS PowerPoint 2007 XML',
    "ppt": 'ppt:MS PowerPoint 97', "odp": "odp",
}
LO_INFILTERS = {"html": "HTML (StarWriter)", "txt": "Text (encoded):UTF8",
                "csv": "Text - txt - csv (StarCalc):44,34,76,1"}
PANDOC_FROM = {"docx": "docx", "odt": "odt", "html": "html", "epub": "epub", "md": "markdown"}
PANDOC_TO = {"docx": "docx", "odt": "odt", "html": "html5", "epub": "epub3", "md": "gfm", "rtf": "rtf",
             "txt": "plain"}


@dataclass(frozen=True)
class Edge:
    src: str
    dst: str
    tool: str      # soffice / pandoc / pdf2docx / fitz
    cost: int


def _edges() -> list[Edge]:
    e: list[Edge] = []
    for group_in, group_out in ((LO_TEXT_IN, LO_TEXT_OUT), (LO_SHEET, LO_SHEET + ["pdf", "html"]),
                                (LO_SLIDES, LO_SLIDES + ["pdf"])):
        for a in group_in:
            for b in group_out:
                if a != b:
                    # HTML из LibreOffice кладёт картинки отдельными файлами — хуже, чем у Pandoc.
                    e.append(Edge(a, b, "soffice", 14 if (b == "html" and a in LO_TEXT_IN) else 10))
    for a in PANDOC_IN:
        for b in PANDOC_OUT:
            if a != b:
                # Pandoc лучше всего для Markdown/EPUB/HTML, для офисных форматов предпочтительнее LibreOffice.
                good = a in ("md", "epub", "html") or b in ("md", "html")
                e.append(Edge(a, b, "pandoc", 8 if good else 12))
    e.append(Edge("pdf", "docx", "pdf2docx", 30))
    e.append(Edge("pdf", "txt", "fitz", 5))
    return e


EDGES = _edges()


def _tool_available(tool: str) -> bool:
    if tool in ("soffice", "pandoc"):
        return tools.find_tool(tool) is not None
    return tools.has_module(tool)


def find_route(src: str, dst: str, only_available: bool = True) -> list[Edge] | None:
    """Кратчайший маршрут конвертации src → dst (алгоритм Дейкстры)."""
    if src == dst:
        return []
    usable = [e for e in EDGES if not only_available or _tool_available(e.tool)]
    best = {src: 0}
    queue: list[tuple[int, str, list[Edge]]] = [(0, src, [])]
    while queue:
        cost, node, path = heapq.heappop(queue)
        if node == dst:
            return path
        if cost > best.get(node, 1 << 30):
            continue
        for e in usable:
            if e.src == node:
                c = cost + e.cost
                if c < best.get(e.dst, 1 << 30):
                    best[e.dst] = c
                    heapq.heappush(queue, (c, e.dst, path + [e]))
    return None


def _route_to(info: MediaInfo, target: str) -> tuple[list[Edge], str | None]:
    """Маршрут до целевого формата. Для картинок — до PDF, второе значение = формат картинок."""
    image_target = None
    final = target
    if target in IMAGE_FORMATS:
        image_target, final = target, "pdf"
    route = find_route(info.ext, final)
    if route is None:
        full = find_route(info.ext, final, only_available=False)
        if full is None:
            raise ConversionError(f"{DOC_FORMATS[info.ext].name} нельзя превратить в {target.upper()}: "
                                  "это разные виды документов.")
        missing = next(e.tool for e in full if not _tool_available(e.tool))
        raise tools.ToolMissing(missing, {"soffice": "документы (LibreOffice)", "pandoc": "Markdown/EPUB/HTML",
                                          "pdf2docx": "PDF → Word", "fitz": "PDF"}[missing])
    if image_target:
        tools.require_module("fitz")
    return route, image_target


# ---------------------------------------------------------------- план (предупреждения)

def plan(info: MediaInfo, target: str, opts: Options) -> Notes:
    n = Notes()
    route, image_target = _route_to(info, target)
    if len(route) > 1:
        steps = " → ".join([route[0].src.upper()] + [e.dst.upper() for e in route])
        n.info(f"Прямого способа нет, конвертация пройдёт в несколько шагов: {steps}.")
    tools_used = {e.tool for e in route}
    family = DOC_FORMATS[info.ext].family
    if "pdf2docx" in tools_used:
        n.danger("PDF хранит не текст с оформлением, а расположение букв на странице. "
                 "Результат будет приблизительным: вёрстка, таблицы и колонки могут съехать, "
                 "сканы останутся картинками без текста.")
    if target == "txt":
        n.warn("Сохранится только текст: оформление, картинки и таблицы пропадут.")
    if target == "md":
        n.warn("Markdown хранит только простую разметку: шрифты, цвета, колонтитулы и сложные "
               "таблицы пропадут. Картинки сохранятся в папку рядом с файлом.")
    if target == "csv" and family == DocFamily.SHEET:
        n.danger("CSV хранит только значения первого листа: формулы, оформление, диаграммы "
                 "и остальные листы пропадут.")
    if target in ("doc", "xls", "ppt"):
        n.info("Старый формат Office 97-2003 может не поддерживать часть современных возможностей.")
    if target == "html" and route and route[-1].tool == "soffice":
        n.info("Картинки будут сохранены отдельными файлами рядом со страницей.")
    if "soffice" in tools_used and target not in ("pdf", "txt", "csv") and not image_target:
        n.info("Конвертирует LibreOffice: оформление может немного отличаться от оригинала "
               "(шрифты, отступы, переносы).")
    if image_target:
        pages = info.pages or "все"
        n.info(f"Каждая страница ({pages}) станет отдельной картинкой, {opts.dpi} точек на дюйм.")
    if info.ext == "csv":
        n.info("CSV читается как UTF-8 с разделителем «запятая».")
    return n


# ---------------------------------------------------------------- выполнение шагов

def _run_cancellable(args: list, cancel: threading.Event | None, timeout: float = 900,
                     cwd: Path | None = None) -> subprocess.CompletedProcess:
    with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as out:
        proc = subprocess.Popen([str(a) for a in args], stdout=out, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, creationflags=tools.NO_WINDOW, cwd=cwd)
        started = time.monotonic()
        while proc.poll() is None:
            if cancel is not None and cancel.wait(0.2):
                proc.kill()
                proc.wait()
                raise Cancelled()
            if cancel is None:
                time.sleep(0.2)
            if time.monotonic() - started > timeout:
                proc.kill()
                proc.wait()
                raise ConversionError("Конвертация документа длилась слишком долго и была остановлена")
        out.seek(0)
        return subprocess.CompletedProcess(args, proc.returncode, out.read(), "")


def _step_soffice(src: Path, dst_ext: str, out_dir: Path, cancel) -> list[Path]:
    exe = tools.require_tool("soffice")
    # Отдельный профиль LibreOffice на каждую задачу — так несколько конвертаций
    # могут идти параллельно и не мешать уже открытому LibreOffice пользователя.
    profile = Path(tempfile.mkdtemp(prefix="lo_profile_"))
    try:
        args = [exe, f"-env:UserInstallation={profile.as_uri()}", "--headless", "--norestore",
                "--nolockcheck", "--nodefault", "--nologo"]
        src_ext = src.suffix.lower().lstrip(".")
        if src_ext in LO_INFILTERS:
            args.append(f"--infilter={LO_INFILTERS[src_ext]}")
        args += ["--convert-to", LO_FILTERS[dst_ext], "--outdir", out_dir, src]
        proc = _run_cancellable(args, cancel)
    finally:
        shutil.rmtree(profile, ignore_errors=True)
    main = out_dir / f"{src.stem}.{dst_ext}"
    if not main.is_file():
        raise ConversionError("LibreOffice не смог сконвертировать документ", proc.stdout[-2000:])
    return [main] + [p for p in out_dir.iterdir() if p != main]


def _step_pandoc(src: Path, dst_ext: str, out_dir: Path, cancel, final_stem: str) -> list[Path]:
    exe = tools.require_tool("pandoc")
    src_ext = src.suffix.lower().lstrip(".")
    src_ext = {"htm": "html", "markdown": "md"}.get(src_ext, src_ext)
    src = src.resolve()
    out = (out_dir / f"{src.stem}.{dst_ext}").resolve()
    args = [exe, src, "-f", PANDOC_FROM[src_ext], "-t", PANDOC_TO[dst_ext], "-o", out, "--standalone"]
    if dst_ext == "html":
        args.append("--embed-resources")       # картинки внутри страницы, один файл
    if dst_ext == "md":
        args.append(f"--extract-media={final_stem}_files")
    if dst_ext == "txt":
        args += ["--wrap=none"]
    proc = _run_cancellable(args, cancel, cwd=out_dir)   # папка с картинками — относительно out_dir
    if proc.returncode != 0 or not out.is_file():
        raise ConversionError("Pandoc не смог сконвертировать документ", proc.stdout[-2000:])
    extra = [p for p in out_dir.iterdir() if p != out]
    return [out] + extra


def _step_pdf2docx(src: Path, out_dir: Path) -> list[Path]:
    tools.require_module("pdf2docx")
    from pdf2docx import Converter
    out = out_dir / f"{src.stem}.docx"
    cv = Converter(str(src))
    try:
        cv.convert(str(out))
    except Exception as exc:
        raise ConversionError("Не удалось распознать структуру PDF", repr(exc)) from exc
    finally:
        cv.close()
    return [out]


def _step_pdf_text(src: Path, out_dir: Path) -> list[Path]:
    import fitz
    out = out_dir / f"{src.stem}.txt"
    with fitz.open(src) as doc:
        text = "\n\f\n".join(page.get_text() for page in doc)
    out.write_text(text, encoding="utf-8")
    return [out]


def _render_pdf(pdf: Path, target: str, out_dir: Path, opts: Options, cancel,
                progress: ProgressFn | None) -> list[Path]:
    import fitz
    from . import image
    files = []
    with fitz.open(pdf) as doc:
        total = doc.page_count
        for i, page in enumerate(doc, 1):
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            pix = page.get_pixmap(dpi=opts.dpi, alpha=False)
            png = out_dir / f"page_{i:04d}.png"
            pix.save(png)
            if target == "png":
                files.append(png)
            else:
                files += image.convert_file(png, target, out_dir, opts, stem=f"page_{i:04d}_c")
                png.unlink()
            if progress:
                progress(i / total)
    return files


def convert(info: MediaInfo, target: str, work_dir: Path, opts: Options,
            progress: ProgressFn | None = None, cancel: threading.Event | None = None,
            final_stem: str = "out") -> list[Path]:
    route, image_target = _route_to(info, target)
    if progress:
        progress(None)
    current = info.path
    outputs: list[Path] = [current]
    for i, edge in enumerate(route):
        # Каждый шаг — в своей папке, чтобы промежуточные файлы не попали в результат.
        step_dir = work_dir / f"step{i}"
        step_dir.mkdir(exist_ok=True)
        match edge.tool:
            case "soffice":
                outputs = _step_soffice(current, edge.dst, step_dir, cancel)
            case "pandoc":
                outputs = _step_pandoc(current, edge.dst, step_dir, cancel, final_stem)
            case "pdf2docx":
                outputs = _step_pdf2docx(current, step_dir)
            case "fitz":
                outputs = _step_pdf_text(current, step_dir)
        current = outputs[0]
        if progress and not image_target:
            progress((i + 1) / len(route))
    if image_target:
        pages_dir = work_dir / "pages"
        pages_dir.mkdir()
        return _render_pdf(current, image_target, pages_dir, opts, cancel, progress)
    return outputs
