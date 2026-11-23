"""Сборка установщика Converter.

Запуск из папки проекта:   py installer\\build.py
Только пересобрать установщик из уже собранной программы (быстро):
                           py installer\\build.py --installer-only

Что делает:
  1. проверяет, что есть всё нужное для сборки (Inno Setup, FFmpeg и др.);
  2. ставит PyInstaller, если его нет;
  3. собирает программу в папку с Converter.exe (Python внутри, ставить его пользователю не нужно);
  4. запускает собранный Converter.exe в режиме самопроверки;
  5. кладёт рядом FFmpeg, ExifTool, Pandoc — их берёт с этого компьютера;
  6. собирает установщик build\\output\\Converter-Setup-<версия>.exe.
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

VERSION = "1.0.0"

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build"
DIST = BUILD / "dist"
WORK = BUILD / "work"
STAGE = BUILD / "components"
OUTPUT = BUILD / "output"
ICON = BUILD / "converter.ico"
ISS = ROOT / "installer" / "converter.iss"

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(ROOT))


def step(n: int, text: str) -> None:
    print(f"\n[{n}/6] {text}", flush=True)


def fail(text: str) -> None:
    print(f"\n⛔ {text}\n", flush=True)
    sys.exit(1)


def run(cmd: list, **kw) -> subprocess.CompletedProcess:
    return subprocess.run([str(c) for c in cmd], **kw)


# ---------------------------------------------------------------- поиск Inno Setup

def find_iscc() -> Path | None:
    candidates = [os.environ.get("ISCC", "")]
    if found := shutil.which("iscc"):
        candidates.append(found)
    for env in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if base:
            candidates += [Path(base) / "Inno Setup 6" / "ISCC.exe",
                           Path(base) / "Programs" / "Inno Setup 6" / "ISCC.exe"]
    try:
        import winreg
        for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            for key in (r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Inno Setup 6_is1",
                        r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\Inno Setup 6_is1"):
                try:
                    with winreg.OpenKey(root, key) as k:
                        location, _ = winreg.QueryValueEx(k, "InstallLocation")
                        candidates.append(Path(location) / "ISCC.exe")
                except OSError:
                    pass
    except ImportError:
        pass
    for c in candidates:
        if c and Path(c).is_file():
            return Path(c)
    return None


# ---------------------------------------------------------------- значок

def make_icon(path: Path) -> None:
    """Значок программы: оранжевый скруглённый квадрат с двумя стрелками (как в окне)."""
    from PIL import Image, ImageDraw
    size = 1024
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, size - 1, size - 1), radius=int(size * 0.22), fill="#E8833A")
    margin, inner = size * 0.18, size * 0.64
    k = inner / 24

    def pt(x: float, y: float) -> tuple[float, float]:
        return margin + x * k, margin + y * k

    width = int(2.6 * k)
    for line in ([(4, 8), (17, 8), (14, 5)], [(20, 16), (7, 16), (10, 19)]):
        pts = [pt(*p) for p in line]
        d.line(pts, fill="#1C1B19", width=width, joint="curve")
        for x, y in (pts[0], pts[-1]):
            r = width / 2
            d.ellipse((x - r, y - r, x + r, y + r), fill="#1C1B19")
    img = img.resize((256, 256), Image.LANCZOS)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


# ---------------------------------------------------------------- основная сборка

def main() -> None:
    if sys.platform != "win32":
        fail("Установщик собирается только в Windows.")
    print(f"Converter {VERSION} — сборка установщика")
    print(f"Python {sys.version.split()[0]}: {sys.executable}")

    only_installer = "--installer-only" in sys.argv
    if only_installer and not (DIST / "Converter" / "Converter.exe").is_file():
        fail("Программа ещё не собрана — запустите сборку без --installer-only.")

    # ---------- 1. проверки
    step(1, "Проверяю, что всё нужное для сборки на месте")
    iscc = find_iscc()
    if iscc is None:
        fail("Не найден Inno Setup — программа, которая собирает установщики.\n"
             "   Установите: winget install -e --id JRSoftware.InnoSetup\n"
             "   и запустите сборку снова в новом окне терминала.")
    print(f"  Inno Setup: {iscc}")

    missing_libs = [m for m in ("PySide6", "PIL", "fitz", "pillow_heif") if importlib.util.find_spec(m) is None]
    if missing_libs:
        fail(f"Не установлены библиотеки: {', '.join(missing_libs)}.\n   Выполните: py -m pip install -r requirements.txt")
    for optional, what in (("pdf2docx", "PDF → Word"), ("rawpy", "RAW-снимки")):
        if importlib.util.find_spec(optional) is None:
            print(f"  · {optional} не установлен — в программе не будет: {what}")

    from core import tools
    found = {name: tools.find_tool(name) for name in ("ffmpeg", "ffprobe", "exiftool", "pandoc", "dcraw_emu")}
    if not found["ffmpeg"] or not found["ffprobe"]:
        fail("Не найден FFmpeg — без него не будет видео и звука.\n"
             "   Установите: winget install -e --id Gyan.FFmpeg")
    checks = {"ffmpeg": ["-version"], "ffprobe": ["-version"], "exiftool": ["-ver"], "pandoc": ["--version"]}
    for name, args in checks.items():
        exe = found[name]
        if exe is None:
            print(f"  · {name} не найден — этого компонента не будет в установщике")
            continue
        proc = run([exe, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        if proc.returncode != 0:
            fail(f"{name} найден ({exe}), но не запускается:\n{proc.stderr.strip()[:500]}")
        print(f"  {name:9} {proc.stdout.splitlines()[0].strip()[:60]}  ({exe})")

    if only_installer:
        defines = [d for name, d in (("exiftool", "/DWithExifTool"), ("pandoc", "/DWithPandoc"),
                                     ("libraw", "/DWithLibRaw")) if (STAGE / name).is_dir()]
        build_installer(iscc, defines)
        return

    # ---------- 2. PyInstaller
    step(2, "Проверяю PyInstaller")
    if importlib.util.find_spec("PyInstaller") is None:
        print("  Ставлю PyInstaller…")
        if run([sys.executable, "-m", "pip", "install", "pyinstaller>=6.22"]).returncode != 0:
            fail("Не удалось установить PyInstaller.")
    import PyInstaller
    print(f"  PyInstaller {PyInstaller.__version__}")

    # ---------- 3. сборка программы
    step(3, "Собираю Converter.exe (несколько минут)")
    for d in (DIST, WORK, STAGE, OUTPUT):
        shutil.rmtree(d, ignore_errors=True)
    make_icon(ICON)
    cmd = [sys.executable, "-m", "PyInstaller", ROOT / "app.py",
           "--name", "Converter", "--windowed", "--onedir", "--noconfirm", "--clean",
           "--icon", ICON, "--distpath", DIST, "--workpath", WORK, "--specpath", BUILD,
           "--paths", ROOT,
           "--collect-submodules", "core", "--collect-submodules", "ui",
           "--collect-all", "pillow_heif",
           "--exclude-module", "tkinter", "--exclude-module", "matplotlib",
           "--log-level", "WARN"]
    if importlib.util.find_spec("rawpy") is not None:
        cmd += ["--collect-all", "rawpy"]
    if importlib.util.find_spec("pdf2docx") is not None:
        cmd += ["--collect-submodules", "pdf2docx"]
    started = time.monotonic()
    if run(cmd).returncode != 0:
        fail("PyInstaller не смог собрать программу — пришлите текст ошибки выше.")
    exe = DIST / "Converter" / "Converter.exe"
    if not exe.is_file():
        fail(f"После сборки не найден {exe}")
    print(f"  Готово за {time.monotonic() - started:.0f} с: {exe}")

    # ---------- 4. самопроверка
    step(4, "Проверяю собранную программу")
    report = BUILD / "selftest.txt"
    report.unlink(missing_ok=True)
    proc = run([exe, "--selftest", report], timeout=180)
    text = report.read_text(encoding="utf-8") if report.exists() else "(отчёт не создан)"
    print("  " + text.strip().replace("\n", "\n  "))
    if proc.returncode != 0:
        fail("Собранная программа не прошла самопроверку — пришлите отчёт выше.")

    # ---------- 5. компоненты
    step(5, "Собираю компоненты: FFmpeg, ExifTool, Pandoc")
    defines = []
    ff = STAGE / "ffmpeg"
    ff.mkdir(parents=True)
    shutil.copy2(found["ffmpeg"], ff / "ffmpeg.exe")
    shutil.copy2(found["ffprobe"], ff / "ffprobe.exe")
    license_file = Path(found["ffmpeg"]).resolve().parent.parent / "LICENSE"
    if license_file.is_file():
        (ff / "licenses").mkdir()
        shutil.copy2(license_file, ff / "licenses" / "FFmpeg-LICENSE.txt")
    if found["exiftool"]:
        et = STAGE / "exiftool"
        et.mkdir(parents=True)
        src = Path(found["exiftool"]).resolve()
        shutil.copy2(src, et / "exiftool.exe")
        if (src.parent / "exiftool_files").is_dir():
            shutil.copytree(src.parent / "exiftool_files", et / "exiftool_files")
        defines.append("/DWithExifTool")
    if found["pandoc"]:
        pd = STAGE / "pandoc"
        pd.mkdir(parents=True)
        shutil.copy2(Path(found["pandoc"]).resolve(), pd / "pandoc.exe")
        defines.append("/DWithPandoc")
    if found["dcraw_emu"] and importlib.util.find_spec("rawpy") is None:
        lr = STAGE / "libraw"
        lr.mkdir(parents=True)
        src = Path(found["dcraw_emu"]).resolve()
        shutil.copy2(src, lr / "dcraw_emu.exe")
        for dll in src.parent.glob("*.dll"):
            shutil.copy2(dll, lr / dll.name)
        defines.append("/DWithLibRaw")
    total = sum(f.stat().st_size for f in STAGE.rglob("*") if f.is_file())
    print(f"  Компоненты: {total / 1e6:.0f} МБ")

    build_installer(iscc, defines)


def build_installer(iscc: Path, defines: list[str]) -> None:
    step(6, "Собираю установщик (сжатие займёт несколько минут)")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    cmd = [iscc, "/Q", f"/DAppVersion={VERSION}", f"/DDistDir={DIST / 'Converter'}", f"/DStageDir={STAGE}",
           f"/DOutputDir={OUTPUT}", f"/DIconFile={ICON}", *defines, ISS]
    if run(cmd).returncode != 0:
        fail("Inno Setup не смог собрать установщик — пришлите текст ошибки выше.")
    setup = OUTPUT / f"Converter-Setup-{VERSION}.exe"
    if not setup.is_file():
        fail(f"Установщик не найден: {setup}")
    print(f"\n✓ Установщик готов: {setup}  ({setup.stat().st_size / 1e6:.0f} МБ)\n")

if __name__ == "__main__":
    main()
