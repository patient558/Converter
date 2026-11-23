"""Элементы окна: карточка файла, кнопка выбора формата, зона перетаскивания и т.п."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QFrame, QHBoxLayout, QLabel, QMenu, QProgressBar,
                               QPushButton, QSizePolicy, QToolButton, QVBoxLayout, QWidget)

from core import Job, Level, Notes, Status, target_name
from core.formats import DOC_FORMATS, Category
from core.probe import MediaInfo

from . import icons
from .theme import Palette

# ---------------------------------------------------------------- форматирование


def human_size(n: float) -> str:
    for unit, step in (("Б", 1), ("КБ", 1024), ("МБ", 1024 ** 2), ("ГБ", 1024 ** 3), ("ТБ", 1024 ** 4)):
        if n < step * 1024 or unit == "ТБ":
            value = n / step
            text = f"{value:.0f}" if value >= 100 or step == 1 else f"{value:.1f}"
            return f"{text.replace('.', ',')} {unit}"
    return f"{n} Б"


def human_duration(seconds: float) -> str:
    s = int(round(seconds))
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def plural(n: int, one: str, few: str, many: str) -> str:
    """plural(5, 'файл', 'файла', 'файлов') → 'файлов'."""
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


CODEC_NAMES = {"h264": "H.264", "hevc": "H.265", "av1": "AV1", "vp9": "VP9", "vp8": "VP8", "mpeg4": "MPEG-4",
               "mpeg2video": "MPEG-2", "prores": "ProRes", "theora": "Theora", "wmv2": "WMV", "wmv3": "WMV",
               "gif": "GIF", "mjpeg": "MJPEG"}


def short_target(target: str) -> str:
    return "APNG" if target == "apng" else target.upper()


def describe(info: MediaInfo) -> str:
    ext = info.path.suffix.lstrip(".").upper() or info.ext.upper()
    parts = [ext]
    match info.category:
        case Category.VIDEO:
            v = info.video[0] if info.video else None
            if v:
                parts += [CODEC_NAMES.get(v.codec, v.codec.upper()), f"{v.width}×{v.height}"]
                if v.is_hdr:
                    parts.append("HDR")
            if info.duration:
                parts.append(human_duration(info.duration))
        case Category.AUDIO:
            a = info.audio[0] if info.audio else None
            if a:
                if a.bit_depth and a.bit_depth > 16:
                    parts.append(f"{a.bit_depth} бит")
                if a.sample_rate:
                    parts.append(f"{a.sample_rate / 1000:g} кГц".replace(".", ","))
            if info.duration:
                parts.append(human_duration(info.duration))
        case Category.IMAGE:
            parts.append(f"{info.width}×{info.height}")
            if info.animated:
                parts.append(f"анимация, {info.frames} {plural(info.frames, 'кадр', 'кадра', 'кадров')}")
            if info.has_alpha:
                parts.append("прозрачность")
        case Category.DOCUMENT:
            parts = [DOC_FORMATS[info.ext].name] if info.ext in DOC_FORMATS else parts
            if info.pages:
                parts.append(f"{info.pages} {plural(info.pages, 'страница', 'страницы', 'страниц')}")
    parts.append(human_size(info.size))
    return " · ".join(parts)


CATEGORY_ICON = {Category.VIDEO: "video", Category.AUDIO: "audio", Category.IMAGE: "image",
                 Category.DOCUMENT: "doc"}


# ---------------------------------------------------------------- кнопка выбора формата

class FormatButton(QToolButton):
    """Кнопка «MP4 ▾» с меню форматов по группам. Недоступные форматы — серые, с причиной в подсказке."""

    chosen = Signal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("Format")
        self.setPopupMode(QToolButton.InstantPopup)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumWidth(96)
        self._groups: dict[str, list[str]] = {}
        self._reason: Callable[[str], str | None] = lambda t: None
        self._current: str | None = None
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        menu.aboutToShow.connect(self._build)
        self.setMenu(menu)

    def set_choices(self, groups: dict[str, list[str]], reason: Callable[[str], str | None]) -> None:
        self._groups = groups
        self._reason = reason

    def set_current(self, target: str | None) -> None:
        self._current = target
        self.setText(short_target(target) if target else "Формат")
        self.setToolTip(target_name(target) if target else "")

    def current(self) -> str | None:
        return self._current

    def _build(self) -> None:
        menu = self.menu()
        menu.clear()
        first = True
        for group, targets in self._groups.items():
            if not targets:
                continue
            if not first:
                menu.addSeparator()
            first = False
            header = menu.addAction(group)
            header.setEnabled(False)
            font = header.font()
            font.setBold(True)
            header.setFont(font)
            for t in targets:
                action = menu.addAction(f"{short_target(t)}\t{target_name(t)}")
                action.setCheckable(True)
                action.setChecked(t == self._current)
                reason = self._reason(t)
                if reason:
                    action.setEnabled(False)
                    action.setToolTip(reason)
                action.triggered.connect(lambda _=False, t=t: self._pick(t))

    def _pick(self, target: str) -> None:
        self.set_current(target)
        self.chosen.emit(target)


# ---------------------------------------------------------------- переключатель «одно для всех / для каждого»

class Segmented(QFrame):
    changed = Signal(int)

    def __init__(self, labels: list[str], parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("SegBox")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(0)
        self.group = QButtonGroup(self)
        for i, text in enumerate(labels):
            b = QPushButton(text)
            b.setObjectName("Seg")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            self.group.addButton(b, i)
            lay.addWidget(b, 1)
        self.group.button(0).setChecked(True)
        self.group.idClicked.connect(self.changed.emit)

    def set_index(self, i: int) -> None:
        self.group.button(i).setChecked(True)

    def index(self) -> int:
        return self.group.checkedId()


# ---------------------------------------------------------------- зоны перетаскивания

class DropZone(QFrame):
    """Большая зона на пустом окне."""

    browse = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("DropZone")
        lay = QVBoxLayout(self)
        lay.setAlignment(Qt.AlignCenter)
        lay.setSpacing(10)
        self.icon = QLabel()
        self.icon.setAlignment(Qt.AlignCenter)
        title = QLabel("Перетащите файлы сюда")
        title.setObjectName("DropTitle")
        title.setAlignment(Qt.AlignCenter)
        sub = QLabel("Видео, звук, изображения и документы — можно сразу много")
        sub.setObjectName("Hint")
        sub.setAlignment(Qt.AlignCenter)
        self.button = QPushButton("Выбрать файлы")
        self.button.setCursor(Qt.PointingHandCursor)
        self.button.clicked.connect(self.browse.emit)
        lay.addWidget(self.icon)
        lay.addWidget(title)
        lay.addWidget(sub)
        lay.addSpacing(6)
        lay.addWidget(self.button, 0, Qt.AlignCenter)

    def set_palette(self, p: Palette) -> None:
        self.icon.setPixmap(icons.pixmap("upload", p.muted, 40, 1.6))

    def set_active(self, active: bool) -> None:
        self.setProperty("active", "true" if active else "false")
        self.style().unpolish(self)
        self.style().polish(self)


class DropStrip(QFrame):
    """Узкая полоса «Перетащите сюда ещё файлы» под списком."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("DropStrip")
        self.setFixedHeight(52)
        lay = QHBoxLayout(self)
        lay.setAlignment(Qt.AlignCenter)
        self.icon = QLabel()
        text = QLabel("Перетащите сюда ещё файлы")
        text.setObjectName("Hint")
        lay.addWidget(self.icon)
        lay.addWidget(text)

    def set_palette(self, p: Palette) -> None:
        self.icon.setPixmap(icons.pixmap("upload", p.muted, 16))

    def set_active(self, active: bool) -> None:
        self.setProperty("active", "true" if active else "false")
        self.style().unpolish(self)
        self.style().polish(self)


# ---------------------------------------------------------------- карточка файла

class ElidedLabel(QLabel):
    """Подпись, которая обрезает длинный текст многоточием, а не просто отрезает край."""

    def __init__(self, text: str = "", mode: Qt.TextElideMode = Qt.ElideRight, parent: QWidget | None = None):
        super().__init__(text, parent)
        self._mode = mode
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        text = self.fontMetrics().elidedText(self.text(), self._mode, self.width())
        self.style().drawItemText(painter, self.rect(), int(Qt.AlignLeft | Qt.AlignVCenter), self.palette(),
                                  self.isEnabled(), text, self.foregroundRole())
        painter.end()


def _rounded(pm: QPixmap, size: int, radius: float, ratio: float = 1.0) -> QPixmap:
    side = int(size * ratio)
    scaled = pm.scaled(side, side, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    x = (scaled.width() - side) // 2
    y = (scaled.height() - side) // 2
    scaled = scaled.copy(x, y, side, side)
    out = QPixmap(side, side)
    out.fill(Qt.transparent)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, side, side), radius * ratio, radius * ratio)
    painter.setClipPath(path)
    painter.drawPixmap(0, 0, scaled)
    painter.end()
    out.setDevicePixelRatio(ratio)
    return out


class FileCard(QFrame):
    target_chosen = Signal(object, str)     # (карточка, формат)
    remove_requested = Signal(object)
    cancel_requested = Signal(object)
    reveal_requested = Signal(object)

    THUMB = 44

    def __init__(self, path: Path, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("Card")
        self.path = path
        self.info: MediaInfo | None = None
        self.analysis_error: str | None = None
        self.target: str | None = None
        self.notes: Notes = Notes()
        self.check_error: str | None = None
        self.job: Job | None = None
        self.work_hint = "Конвертация"
        self._thumb: QPixmap | None = None
        self._palette: Palette | None = None
        self._manual = False

        root = QHBoxLayout(self)
        root.setContentsMargins(14, 12, 10, 12)
        root.setSpacing(14)

        self.thumb = QLabel()
        self.thumb.setObjectName("Thumb")
        self.thumb.setFixedSize(self.THUMB, self.THUMB)
        self.thumb.setAlignment(Qt.AlignCenter)
        root.addWidget(self.thumb, 0, Qt.AlignTop)

        middle = QVBoxLayout()
        middle.setSpacing(3)
        self.name = ElidedLabel(path.name, Qt.ElideMiddle)
        self.name.setObjectName("Name")
        self.name.setToolTip(str(path))
        self.meta = ElidedLabel("Анализ файла…")
        self.meta.setObjectName("Meta")
        self.status_row = QWidget()
        sr = QHBoxLayout(self.status_row)
        sr.setContentsMargins(0, 0, 0, 0)
        sr.setSpacing(6)
        self.status_icon = QLabel()
        self.status_text = ElidedLabel()
        sr.addWidget(self.status_icon)
        sr.addWidget(self.status_text, 1)
        self.progress_row = QWidget()
        pr = QHBoxLayout(self.progress_row)
        pr.setContentsMargins(0, 5, 0, 0)
        pr.setSpacing(10)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.detail = QLabel()
        self.detail.setObjectName("Meta")
        pr.addWidget(self.bar, 1)
        pr.addWidget(self.detail)
        middle.addWidget(self.name)
        middle.addWidget(self.meta)
        middle.addWidget(self.status_row)
        middle.addWidget(self.progress_row)
        root.addLayout(middle, 1)

        self.arrow = QLabel()
        root.addWidget(self.arrow)
        self.format_button = FormatButton()
        self.format_button.chosen.connect(lambda t: self.target_chosen.emit(self, t))
        self.chip = QLabel()
        self.chip.setObjectName("Chip")
        self.chip.setAlignment(Qt.AlignCenter)
        self.chip.setMinimumWidth(52)
        root.addWidget(self.format_button, 0, Qt.AlignVCenter)
        root.addWidget(self.chip, 0, Qt.AlignVCenter)

        right = QHBoxLayout()
        right.setSpacing(2)
        right.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.pct = QLabel()
        self.pct.setObjectName("Pct")
        self.waiting = QLabel("В очереди")
        self.waiting.setObjectName("Meta")
        self.reveal = QPushButton("Показать")
        self.reveal.setObjectName("Link")
        self.reveal.setToolTip("Открыть папку и выделить готовый файл")
        self.reveal.setMinimumWidth(self.reveal.fontMetrics().horizontalAdvance("Показать") + 24)
        self.reveal.setCursor(Qt.PointingHandCursor)
        self.reveal.clicked.connect(lambda: self.reveal_requested.emit(self))
        self.cancel = QToolButton()
        self.cancel.setObjectName("Icon")
        self.cancel.setToolTip("Отменить")
        self.cancel.setCursor(Qt.PointingHandCursor)
        self.cancel.clicked.connect(lambda: self.cancel_requested.emit(self))
        self.remove = QToolButton()
        self.remove.setObjectName("Icon")
        self.remove.setToolTip("Убрать из списка")
        self.remove.setCursor(Qt.PointingHandCursor)
        self.remove.clicked.connect(lambda: self.remove_requested.emit(self))
        for w in (self.pct, self.waiting, self.reveal, self.cancel, self.remove):
            right.addWidget(w)
        holder = QWidget()
        holder.setFixedWidth(128)
        holder.setLayout(right)
        root.addWidget(holder)

        self.refresh()

    # --- данные
    def set_analysis(self, info: MediaInfo | None, error: str | None, thumb: bytes | None) -> None:
        self.info = info
        self.analysis_error = error
        if thumb:
            pm = QPixmap()
            if pm.loadFromData(thumb):
                self._thumb = _rounded(pm, self.THUMB, 8, self.devicePixelRatioF())
        self.meta.setText(describe(info) if info else "Не удалось прочитать файл")
        self.refresh()

    def set_target(self, target: str | None, notes: Notes, check_error: str | None) -> None:
        self.target = target
        self.notes = notes
        self.check_error = check_error
        self.format_button.set_current(target)
        self.chip.setText(short_target(target) if target else "—")
        text = " ".join(n.text for n in notes)
        if "на видеокарте" in text:
            self.work_hint = "Кодирование на видеокарте"
        elif "перекодируется" in text:
            self.work_hint = "Перекодирование"
        elif "копируется" in text:
            self.work_hint = "Копирование без потерь"
        else:
            self.work_hint = "Конвертация"
        self.refresh()

    def set_manual(self, manual: bool) -> None:
        self._manual = manual
        self.refresh()

    def set_palette(self, p: Palette) -> None:
        self._palette = p
        self.arrow.setPixmap(icons.pixmap("arrow", p.muted, 16))
        self.cancel.setIcon(icons.icon("close", p.muted, 14))
        self.remove.setIcon(icons.icon("close", p.muted, 14))
        self.refresh()

    @property
    def busy(self) -> bool:
        return self.job is not None and self.job.status in (Status.PENDING, Status.RUNNING)

    @property
    def ready(self) -> bool:
        """Можно отправлять на конвертацию."""
        return (self.info is not None and self.target is not None and self.check_error is None
                and not self.busy and not (self.job and self.job.status == Status.DONE))

    # --- отображение
    def _status(self, kind: str, text: str, tooltip: str = "") -> None:
        p = self._palette
        names = {"warn": "Warn", "danger": "Danger", "ok": "Ok", "muted": "Meta"}
        self.status_text.setObjectName(names[kind])
        self.status_text.style().unpolish(self.status_text)
        self.status_text.style().polish(self.status_text)
        self.status_text.setText(text)
        self.status_text.setToolTip(tooltip)
        if p:
            icon_name = {"warn": "warn", "danger": "error", "ok": "check"}.get(kind)
            color = {"warn": p.warn, "danger": p.danger, "ok": p.ok}.get(kind, p.muted)
            self.status_icon.setPixmap(icons.pixmap(icon_name, color, 13, 2.4) if icon_name else QPixmap())
            self.status_icon.setVisible(icon_name is not None)
        self.status_row.setVisible(bool(text))

    def refresh(self) -> None:
        p = self._palette
        if self._thumb is not None:
            self.thumb.setPixmap(self._thumb)
        elif p:
            name = CATEGORY_ICON.get(self.info.category, "doc") if self.info else "doc"
            self.thumb.setPixmap(icons.pixmap(name, p.muted, 20, 1.8))

        job = self.job
        running = job is not None and job.status == Status.RUNNING
        pending = job is not None and job.status == Status.PENDING
        done = job is not None and job.status == Status.DONE

        self.progress_row.setVisible(running)
        self.pct.setVisible(running)
        self.cancel.setVisible(running or pending)
        self.waiting.setVisible(pending)
        self.reveal.setVisible(done)
        self.remove.setVisible(not running and not pending)

        has_target = self.info is not None and self.analysis_error is None
        self.arrow.setVisible(has_target)
        self.format_button.setVisible(has_target and self._manual and not (running or pending))
        self.chip.setVisible(has_target and (not self._manual or running or pending))

        if self.info is None and self.analysis_error is None:
            self._status("muted", "")
            return
        if self.analysis_error:
            self._status("danger", self.analysis_error)
            return
        if running:
            value = job.progress
            if value is None:
                self.bar.setRange(0, 0)          # бегущая полоса: длительность неизвестна
                self.pct.setText("")
            else:
                self.bar.setRange(0, 1000)
                self.bar.setValue(int(value * 1000))
                self.pct.setText(f"{value * 100:.0f}%")
            self.detail.setText(self.work_hint)
            self._status("muted", "")
            return
        if done:
            outs = job.outputs
            size = sum(o.stat().st_size for o in outs if o.exists()) if outs else 0
            extra = f" · {len(outs)} {plural(len(outs), 'файл', 'файла', 'файлов')}" if len(outs) > 1 else ""
            self._status("ok", f"Готово · {human_size(size)}{extra}", "\n".join(str(o) for o in outs))
            return
        if job is not None and job.status == Status.FAILED:
            self._status("danger", f"Ошибка: {job.error}", job.details or job.error)
            return
        if job is not None and job.status == Status.CANCELLED:
            self._status("muted", "Отменено")
            return
        if job is not None and job.status == Status.SKIPPED:
            self._status("muted", "Пропущено: файл с таким именем уже есть")
            return
        if pending:
            self._status("muted", "")
            return
        if self.check_error:
            self._status("danger", self.check_error)
            return
        problems = self.notes.problems()
        if problems:
            worst = max(problems, key=lambda n: n.level)
            more = f" (и ещё {len(problems) - 1})" if len(problems) > 1 else ""
            kind = "danger" if worst.level == Level.DANGER else "warn"
            self._status(kind, _first_sentence(worst.text) + more, "\n\n".join(n.text for n in self.notes))
        else:
            self._status("muted", "")
            self.status_row.setToolTip("\n\n".join(n.text for n in self.notes))


def _first_sentence(text: str) -> str:
    """Короткая версия предупреждения для карточки; полный текст — в подсказке."""
    for sep in (": ", ". "):
        head, found, _ = text.partition(sep)
        if found and 20 <= len(head) <= 90:
            return head
    return text if len(text) <= 90 else text[:87] + "…"


# ---------------------------------------------------------------- строка группы в правой панели

class GroupRow(QWidget):
    def __init__(self, label: str, count: str, parent: QWidget | None = None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        texts = QVBoxLayout()
        texts.setSpacing(0)
        title = QLabel(label)
        title.setStyleSheet("font-weight: 500;")
        sub = QLabel(count)
        sub.setObjectName("Meta")
        texts.addWidget(title)
        texts.addWidget(sub)
        lay.addLayout(texts, 1)
        self.button = FormatButton()
        self.button.setMinimumWidth(118)
        lay.addWidget(self.button)
