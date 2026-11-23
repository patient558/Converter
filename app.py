"""Converter — запуск оконной программы.

    py app.py                 открыть окно
    py app.py файл1 файл2     открыть окно сразу с этими файлами («Открыть с помощью»)
    Converter.exe --selftest путь\\отчёт.txt
                              проверка собранной программы: все ли библиотеки на месте
"""
from __future__ import annotations

import os
import sys


def _selftest(report_path: str) -> int:
    """Импортирует всё, что нужно программе, и пишет отчёт. Используется сборщиком установщика."""
    lines, ok = [], True
    for module in ("PySide6.QtWidgets", "PySide6.QtSvg", "PIL", "fitz", "pillow_heif", "pdf2docx", "rawpy",
                   "core", "core.converters.media", "core.converters.image", "core.converters.document",
                   "ui.main_window"):
        try:
            __import__(module)
            lines.append(f"OK      {module}")
        except Exception as exc:
            optional = module in ("rawpy", "pdf2docx")
            ok = ok and optional
            lines.append(f"{'нет' if optional else 'ОШИБКА'}  {module}: {exc}")
    try:
        from core import tools
        for name, value in tools.status().items():
            lines.append(f"        {name:12} {value or '— не найден'}")
    except Exception as exc:
        ok = False
        lines.append(f"ОШИБКА  core.tools: {exc}")
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return 0 if ok else 1


def main() -> int:
    # В собранной оконной программе нет консоли: sys.stdout/stderr = None.
    # Перенаправляем их «в никуда», чтобы print или логирование в библиотеках не уронили программу.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

    if len(sys.argv) >= 3 and sys.argv[1] == "--selftest":
        return _selftest(sys.argv[2])

    if sys.platform == "win32":
        try:
            # Своя иконка на панели задач, а не значок Python.
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Converter.App")
        except Exception:
            pass

    from PySide6.QtWidgets import QApplication

    app = QApplication(sys.argv)
    app.setApplicationName("Converter")
    app.setOrganizationName("Converter")
    app.setStyle("Fusion")

    from ui.main_window import MainWindow
    window = MainWindow()
    window.show()
    if len(sys.argv) > 1:
        window.add_paths(sys.argv[1:])
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
