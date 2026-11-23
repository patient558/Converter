"""Диалоги: предупреждения перед стартом и совпадение имён файлов."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
                               QVBoxLayout, QWidget)

from core import ConflictPolicy, Level, Note

from . import icons
from .theme import Palette
from .widgets import plural, short_target


class _Base(QDialog):
    def __init__(self, parent: QWidget, p: Palette, title: str, subtitle: str, icon_name: str, icon_color: str):
        super().__init__(parent)
        self.setObjectName("Dialog")
        self.setWindowTitle("Converter")
        self.setModal(True)
        self.setMinimumWidth(560)
        self.p = p
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 20)
        root.setSpacing(14)

        head = QHBoxLayout()
        head.setSpacing(14)
        badge = QLabel()
        badge.setFixedSize(36, 36)
        badge.setAlignment(Qt.AlignCenter)
        badge.setStyleSheet(f"background: {p.soft}; border-radius: 9px;")
        badge.setPixmap(icons.pixmap(icon_name, icon_color, 18, 2.2))
        head.addWidget(badge, 0, Qt.AlignTop)
        texts = QVBoxLayout()
        texts.setSpacing(4)
        t = QLabel(title)
        t.setStyleSheet("font-size: 13pt; font-weight: 600;")
        s = QLabel(subtitle)
        s.setObjectName("Hint")
        s.setWordWrap(True)
        texts.addWidget(t)
        texts.addWidget(s)
        head.addLayout(texts, 1)
        root.addLayout(head)
        self.body = QVBoxLayout()
        self.body.setSpacing(10)
        root.addLayout(self.body, 1)
        self.buttons = QHBoxLayout()
        self.buttons.setSpacing(10)
        self.buttons.addStretch(1)
        root.addLayout(self.buttons)

    def add_button(self, text: str, accent: bool = False) -> QPushButton:
        b = QPushButton(text)
        b.setCursor(Qt.PointingHandCursor)
        if accent:
            b.setObjectName("Accent")
            b.setStyleSheet("padding: 9px 20px; font-size: 10pt;")
            b.setDefault(True)
        self.buttons.addWidget(b)
        return b


class WarningsDialog(_Base):
    """«Перед конвертацией»: что изменится в каждом файле. Продолжить или отменить."""

    def __init__(self, parent: QWidget, p: Palette, items: list[tuple[str, str, list[Note]]], total: int):
        n = len(items)
        rest = total - n
        subtitle = (f"В {n} {plural(n, 'файле', 'файлах', 'файлах')} что-то изменится."
                    + (f" Остальные {rest} сконвертируются без потерь." if rest > 0 else ""))
        super().__init__(parent, p, "Перед конвертацией", subtitle, "warn", p.warn)

        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        for name, target, notes in items:
            box = QFrame()
            box.setObjectName("NoteBox")
            bl = QVBoxLayout(box)
            bl.setContentsMargins(14, 12, 14, 12)
            bl.setSpacing(6)
            title = QLabel(f"<b>{_esc(name)}</b>  <span style='color:{p.muted}'>→ {short_target(target)}</span>")
            bl.addWidget(title)
            for note in notes:
                color = p.danger if note.level == Level.DANGER else p.warn
                row = QHBoxLayout()
                row.setSpacing(8)
                ic = QLabel()
                ic.setPixmap(icons.pixmap("error" if note.level == Level.DANGER else "warn", color, 13, 2.4))
                row.addWidget(ic, 0, Qt.AlignTop)
                text = QLabel(note.text)
                text.setWordWrap(True)
                text.setStyleSheet(f"color: {color};")
                row.addWidget(text, 1)
                bl.addLayout(row)
            lay.addWidget(box)
        lay.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)
        scroll.setMinimumHeight(min(120 + 90 * n, 420))
        self.body.addWidget(scroll)

        self.add_button("Отмена").clicked.connect(self.reject)
        self.add_button("Продолжить", accent=True).clicked.connect(self.accept)


class ConflictDialog(_Base):
    """Файлы с такими именами уже есть: заменить все / пропустить / переименовать."""

    def __init__(self, parent: QWidget, p: Palette, names: list[str]):
        n = len(names)
        subtitle = (f"В выбранной папке уже есть {n} {plural(n, 'файл', 'файла', 'файлов')} "
                    "с такими же именами.")
        super().__init__(parent, p, "Файлы уже существуют", subtitle, "folder", p.muted)
        shown = names[:8]
        listing = QLabel("\n".join(shown) + (f"\n… и ещё {n - len(shown)}" if n > len(shown) else ""))
        listing.setObjectName("Hint")
        listing.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.body.addWidget(listing)
        self.policy: ConflictPolicy | None = None

        cancel = self.add_button("Отмена")
        cancel.clicked.connect(self.reject)
        for text, policy, accent in (("Пропустить", ConflictPolicy.SKIP, False),
                                     ("Заменить все", ConflictPolicy.REPLACE, False),
                                     ("Переименовать", ConflictPolicy.RENAME, True)):
            b = self.add_button(text, accent)
            b.clicked.connect(lambda _=False, pol=policy: self._choose(pol))

    def _choose(self, policy: ConflictPolicy) -> None:
        self.policy = policy
        self.accept()


def _esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
