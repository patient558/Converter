"""Главное окно Converter."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QObject, QSettings, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QActionGroup, QDesktopServices
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QFrame, QGridLayout,
                               QHBoxLayout, QLabel, QMainWindow, QMenu, QMessageBox, QProgressBar, QPushButton,
                               QScrollArea, QStackedWidget, QSystemTrayIcon, QToolButton, QVBoxLayout,
                               QWidget)

from core import (ConflictPolicy, ConversionError, Job, JobQueue, Notes, Options, Status, ToolMissing,
                  check, hwaccel, output_extension, target_name, targets_for, unavailable_reason)
from core.formats import Category, all_input_extensions
from core.jobs import unique_path

from . import icons
from .analysis import analyze_file, default_target
from .dialogs import ConflictDialog, WarningsDialog
from .theme import DEFAULT_THEME, THEMES, Palette, apply_palette, apply_title_bar
from .widgets import DropStrip, DropZone, FileCard, GroupRow, Segmented, plural

GROUP_LABELS = {Category.VIDEO: "Видео", Category.AUDIO: "Звук", Category.IMAGE: "Изображения",
                Category.DOCUMENT: "Документы"}

# Дополнительные настройки: (подпись, поле Options, [(текст, значение), …])
ADVANCED = [
    ("Видеокодек", "video_codec", [("Авто", None), ("H.264", "h264"), ("H.265 (HEVC)", "hevc"),
                                    ("AV1", "av1"), ("VP9", "vp9")]),
    ("Качество видео", "video_quality", [("Авто", None), ("Высокое", "high"), ("Среднее", "medium"),
                                         ("Низкое", "low")]),
    ("Размер кадра", "height", [("Как у исходника", None), ("2160p (4K)", 2160), ("1440p", 1440),
                                ("1080p", 1080), ("720p", 720), ("480p", 480)]),
    ("Частота кадров", "fps", [("Как у исходника", None), ("60", 60.0), ("30", 30.0), ("25", 25.0),
                               ("24", 24.0)]),
    ("Битрейт звука", "audio_bitrate", [("Авто", None), ("320 кбит/с", "320k"), ("256 кбит/с", "256k"),
                                        ("192 кбит/с", "192k"), ("128 кбит/с", "128k")]),
    ("Качество фото", "image_quality", [("Авто", None), ("100", 100), ("95", 95), ("90", 90), ("80", 80),
                                        ("70", 70)]),
    ("Кадры из видео", "frames_fps", [("1 в секунду", 1.0), ("2 в секунду", 2.0), ("Раз в 5 секунд", 0.2),
                                      ("Раз в 10 секунд", 0.1)]),
    ("PDF в картинки", "dpi", [("200 точек/дюйм", 200), ("150 точек/дюйм", 150), ("300 точек/дюйм", 300)]),
]


class Bridge(QObject):
    """Передаёт события из фоновых потоков в главный (Qt сам ставит их в очередь)."""
    analyzed = Signal(object, object, object, object)   # карточка, info, ошибка, миниатюра
    job_updated = Signal(object)
    gpu_ready = Signal(object)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = QSettings()
        self.palette_: Palette = THEMES.get(self.settings.value("theme", DEFAULT_THEME), THEMES[DEFAULT_THEME])
        self.cards: list[FileCard] = []
        self.manual = self.settings.value("manual", False, type=bool)
        self.group_targets: dict[Category, str] = {}
        self.group_rows: dict[Category, GroupRow] = {}
        self.batch: list[Job] = []
        self.batch_started = 0.0
        self.batch_reported = True
        self.cards_by_job: dict[int, FileCard] = {}
        self.gpu_name: str | None = None
        self.gpu_checked = False        # пока видеокарта проверяется, предупреждения считаем без неё
        self.tray: QSystemTrayIcon | None = None

        self.bridge = Bridge()
        self.bridge.analyzed.connect(self._on_analyzed)
        self.bridge.job_updated.connect(self._on_job_updated)
        self.bridge.gpu_ready.connect(self._on_gpu_ready)
        self.pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="analyze")
        self.queue = JobQueue(on_update=self.bridge.job_updated.emit)

        self.setWindowTitle("Converter")
        self.setMinimumSize(980, 640)
        self.resize(1160, 780)
        self.setAcceptDrops(True)
        self._build()
        geometry = self.settings.value("geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)
        self.apply_theme(self.palette_.key)
        self._refresh_all()

        # Видеокарту проверяем заранее и в фоне: это пробное кодирование на пару секунд.
        def warm():
            try:
                hwaccel.working_gpu_encoders()
                return hwaccel.gpu_vendor()
            except Exception:
                return None
        self.pool.submit(warm).add_done_callback(lambda f: self.bridge.gpu_ready.emit(f.result()))

    # ================================================================= построение окна

    def _build(self) -> None:
        root = QWidget()
        root.setObjectName("Root")
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ---------- слева: файлы
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(20, 18, 20, 0)
        lv.setSpacing(14)

        header = QHBoxLayout()
        header.setSpacing(10)
        title = QLabel("Файлы")
        title.setObjectName("Title")
        self.count_badge = QLabel("0")
        self.count_badge.setObjectName("Badge")
        header.addWidget(title)
        header.addWidget(self.count_badge)
        header.addStretch(1)
        self.theme_button = QToolButton()
        self.theme_button.setObjectName("Theme")
        self.theme_button.setPopupMode(QToolButton.InstantPopup)
        self.theme_button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.theme_button.setCursor(Qt.PointingHandCursor)
        self.theme_button.setToolTip("Тема оформления")
        theme_menu = QMenu(self.theme_button)
        self.theme_actions = QActionGroup(self)
        for key, pal in THEMES.items():
            act = QAction(pal.label, self, checkable=True)
            act.setData(key)
            act.triggered.connect(lambda _=False, k=key: self.apply_theme(k))
            self.theme_actions.addAction(act)
            theme_menu.addAction(act)
        self.theme_button.setMenu(theme_menu)
        header.addWidget(self.theme_button)
        self.add_button = QPushButton("Добавить файлы")
        self.add_button.setCursor(Qt.PointingHandCursor)
        self.add_button.clicked.connect(self.browse)
        header.addWidget(self.add_button)
        self.clear_button = QPushButton("Очистить")
        self.clear_button.setObjectName("Ghost")
        self.clear_button.setCursor(Qt.PointingHandCursor)
        self.clear_button.clicked.connect(self.clear)
        header.addWidget(self.clear_button)
        lv.addLayout(header)

        self.stack = QStackedWidget()
        self.drop_zone = DropZone()
        self.drop_zone.browse.connect(self.browse)
        self.stack.addWidget(self.drop_zone)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        list_host = QWidget()
        self.list_layout = QVBoxLayout(list_host)
        self.list_layout.setContentsMargins(0, 0, 4, 12)
        self.list_layout.setSpacing(8)
        self.drop_strip = DropStrip()
        self.list_layout.addWidget(self.drop_strip)
        self.list_layout.addStretch(1)
        self.scroll.setWidget(list_host)
        self.stack.addWidget(self.scroll)
        lv.addWidget(self.stack, 1)

        self.footer = QFrame()
        self.footer.setObjectName("Footer")
        self.footer.setFixedHeight(72)
        fl = QHBoxLayout(self.footer)
        fl.setContentsMargins(0, 10, 0, 12)
        fl.setSpacing(14)
        progress_box = QVBoxLayout()
        progress_box.setSpacing(6)
        texts = QHBoxLayout()
        self.done_label = QLabel()
        self.done_label.setObjectName("Meta")
        self.eta_label = QLabel()
        self.eta_label.setObjectName("Meta")
        texts.addWidget(self.done_label)
        texts.addStretch(1)
        texts.addWidget(self.eta_label)
        self.total_bar = QProgressBar()
        self.total_bar.setRange(0, 1000)
        self.total_bar.setTextVisible(False)
        progress_box.addLayout(texts)
        progress_box.addWidget(self.total_bar)
        fl.addLayout(progress_box, 1)
        self.pause_button = QPushButton("Пауза")
        self.pause_button.setCursor(Qt.PointingHandCursor)
        self.pause_button.clicked.connect(self.toggle_pause)
        self.cancel_all_button = QPushButton("Отменить всё")
        self.cancel_all_button.setObjectName("Ghost")
        self.cancel_all_button.setCursor(Qt.PointingHandCursor)
        self.cancel_all_button.clicked.connect(self.cancel_all)
        fl.addWidget(self.pause_button)
        fl.addWidget(self.cancel_all_button)
        lv.addWidget(self.footer)
        self.footer.hide()

        outer.addWidget(left, 1)

        # ---------- справа: панель
        panel = QFrame()
        panel.setObjectName("Panel")
        panel.setFixedWidth(340)
        pv = QVBoxLayout(panel)
        pv.setContentsMargins(0, 0, 0, 0)
        pv.setSpacing(0)
        panel_scroll = QScrollArea()
        panel_scroll.setWidgetResizable(True)
        panel_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        content = QWidget()
        cv = QVBoxLayout(content)
        cv.setContentsMargins(20, 20, 20, 20)
        cv.setSpacing(22)

        fmt = QVBoxLayout()
        fmt.setSpacing(10)
        fmt.addWidget(_section("ФОРМАТ РЕЗУЛЬТАТА"))
        self.mode = Segmented(["Одно для всех", "Для каждого"])
        self.mode.set_index(1 if self.manual else 0)
        self.mode.changed.connect(lambda i: self.set_manual(i == 1))
        fmt.addWidget(self.mode)
        self.groups_box = QVBoxLayout()
        self.groups_box.setSpacing(8)
        fmt.addLayout(self.groups_box)
        self.manual_hint = QLabel("Формат выбирается в карточке каждого файла слева.")
        self.manual_hint.setObjectName("Hint")
        self.manual_hint.setWordWrap(True)
        fmt.addWidget(self.manual_hint)
        self.empty_hint = QLabel("Добавьте файлы — здесь появится выбор формата.")
        self.empty_hint.setObjectName("Hint")
        self.empty_hint.setWordWrap(True)
        fmt.addWidget(self.empty_hint)
        cv.addLayout(fmt)

        adv = QVBoxLayout()
        adv.setSpacing(12)
        self.adv_toggle = QPushButton("ДОПОЛНИТЕЛЬНО")
        self.adv_toggle.setObjectName("Ghost")
        self.adv_toggle.setCursor(Qt.PointingHandCursor)
        self.adv_toggle.setLayoutDirection(Qt.RightToLeft)
        self.adv_toggle.setStyleSheet("padding: 0; font-size: 8pt; font-weight: 600;")
        self.adv_toggle.clicked.connect(self.toggle_advanced)
        adv.addWidget(self.adv_toggle, 0, Qt.AlignLeft)
        self.adv_summary = QLabel()
        self.adv_summary.setObjectName("Hint")
        self.adv_summary.setWordWrap(True)
        adv.addWidget(self.adv_summary)
        self.adv_body = QWidget()
        grid = QGridLayout(self.adv_body)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        self.adv_combos: dict[str, QComboBox] = {}
        for row, (label, field, choices) in enumerate(ADVANCED):
            grid.addWidget(QLabel(label), row, 0)
            combo = QComboBox()
            combo.setCursor(Qt.PointingHandCursor)
            for text, value in choices:
                combo.addItem(text, value)
            saved = self.settings.value(f"adv/{field}", 0, type=int)
            combo.setCurrentIndex(saved if 0 <= saved < combo.count() else 0)
            combo.currentIndexChanged.connect(self._options_changed)
            self.adv_combos[field] = combo
            grid.addWidget(combo, row, 1)
        self.gpu_check = QCheckBox("Использовать видеокарту")
        self.gpu_check.setChecked(self.settings.value("adv/use_gpu", True, type=bool))
        self.gpu_check.toggled.connect(self._options_changed)
        self.force_check = QCheckBox("Всегда перекодировать полностью")
        self.force_check.setToolTip("Обычно программа копирует то, что не нужно менять, — так быстрее и без потерь.")
        self.force_check.setChecked(self.settings.value("adv/force", False, type=bool))
        self.force_check.toggled.connect(self._options_changed)
        grid.addWidget(self.gpu_check, len(ADVANCED), 0, 1, 2)
        grid.addWidget(self.force_check, len(ADVANCED) + 1, 0, 1, 2)
        reset = QPushButton("Сбросить настройки")
        reset.setObjectName("Ghost")
        reset.setCursor(Qt.PointingHandCursor)
        reset.clicked.connect(self.reset_advanced)
        grid.addWidget(reset, len(ADVANCED) + 2, 0, 1, 2, Qt.AlignLeft)
        adv.addWidget(self.adv_body)
        self.adv_open = self.settings.value("adv/open", False, type=bool)
        cv.addLayout(adv)

        after = QVBoxLayout()
        after.setSpacing(10)
        after.addWidget(_section("ПОСЛЕ ЗАВЕРШЕНИЯ"))
        self.after_open = QCheckBox("Открыть папку с результатом")
        self.after_notify = QCheckBox("Показать уведомление")
        self.after_sound = QCheckBox("Воспроизвести звук")
        for box, key, default in ((self.after_open, "after/open", True), (self.after_notify, "after/notify", True),
                                  (self.after_sound, "after/sound", False)):
            box.setChecked(self.settings.value(key, default, type=bool))
            box.setCursor(Qt.PointingHandCursor)
            box.toggled.connect(lambda v, k=key: self.settings.setValue(k, v))
            after.addWidget(box)
        cv.addLayout(after)
        cv.addStretch(1)
        panel_scroll.setWidget(content)
        pv.addWidget(panel_scroll, 1)

        pfoot = QFrame()
        pfoot.setObjectName("PanelFooter")
        pf = QVBoxLayout(pfoot)
        pf.setContentsMargins(20, 16, 20, 18)
        pf.setSpacing(10)
        self.save_button = QPushButton("Сохранить…")
        self.save_button.setObjectName("Accent")
        self.save_button.setCursor(Qt.PointingHandCursor)
        self.save_button.clicked.connect(self.save)
        pf.addWidget(self.save_button)
        note = QLabel("Исходные файлы не изменяются")
        note.setObjectName("Meta")
        note.setAlignment(Qt.AlignCenter)
        pf.addWidget(note)
        pv.addWidget(pfoot)

        outer.addWidget(panel)

        self.footer_timer = QTimer(self)
        self.footer_timer.setInterval(1000)
        self.footer_timer.timeout.connect(self._update_footer)

    # ================================================================= тема

    def apply_theme(self, key: str) -> None:
        p = THEMES.get(key, THEMES[DEFAULT_THEME])
        self.palette_ = p
        self.settings.setValue("theme", key)
        app = QApplication.instance()
        apply_palette(app, p)
        app_icon = icons.app_icon(p.accent, p.on_accent)
        app.setWindowIcon(app_icon)
        self.setWindowIcon(app_icon)
        apply_title_bar(self, p)
        for act in self.theme_actions.actions():
            act.setChecked(act.data() == key)
        self.theme_button.setText(p.label)
        self.theme_button.setIcon(icons.icon("theme", p.muted, 14))
        self.add_button.setIcon(icons.icon("plus", p.text, 14))
        self.save_button.setIcon(icons.icon("save", p.on_accent, 16, 2.2))
        self.pause_button.setIcon(icons.icon("play" if self.queue.paused else "pause", p.text, 13))
        self.drop_zone.set_palette(p)
        self.drop_strip.set_palette(p)
        for card in self.cards:
            card.set_palette(p)
        self._update_adv_toggle()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_title_bar(self, self.palette_)

    # ================================================================= добавление файлов

    def browse(self) -> None:
        exts = " ".join(f"*.{e}" for e in sorted(all_input_extensions()))
        start = self.settings.value("dirs/open", str(Path.home()))
        files, _ = QFileDialog.getOpenFileNames(self, "Выберите файлы", start,
                                                f"Все поддерживаемые файлы ({exts});;Все файлы (*)")
        if files:
            self.settings.setValue("dirs/open", str(Path(files[0]).parent))
            self.add_paths(files)

    def add_paths(self, paths) -> None:
        supported = all_input_extensions()
        existing = {c.path.resolve() for c in self.cards}
        new_files: list[Path] = []
        for raw in paths:
            path = Path(raw)
            if path.is_dir():
                # Папку раскрываем: берём все поддерживаемые файлы внутри.
                for f in sorted(path.rglob("*")):
                    if f.is_file() and f.suffix.lstrip(".").lower() in supported:
                        new_files.append(f)
            elif path.is_file():
                new_files.append(path)
        added = 0
        for f in new_files:
            resolved = f.resolve()
            if resolved in existing:
                continue
            existing.add(resolved)
            card = FileCard(f)
            card.set_palette(self.palette_)
            card.set_manual(self.manual)
            card.target_chosen.connect(self._on_card_target)
            card.remove_requested.connect(self.remove_card)
            card.cancel_requested.connect(lambda c: c.job and self.queue.cancel(c.job))
            card.reveal_requested.connect(lambda c: c.job and c.job.outputs and reveal(c.job.outputs[0]))
            self.cards.append(card)
            self.list_layout.insertWidget(self.list_layout.count() - 2, card)
            self.pool.submit(analyze_file, f).add_done_callback(
                lambda fut, c=card: self.bridge.analyzed.emit(c, *fut.result()))
            added += 1
        if added:
            self._refresh_all()

    def _on_analyzed(self, card: FileCard, info, error, thumb) -> None:
        if card not in self.cards:
            return
        card.set_analysis(info, error, thumb)
        if info is not None:
            if self.manual:
                card.target = default_target(info)
            else:
                cat = info.category
                if cat not in self.group_targets or not self._target_fits(cat, self.group_targets[cat], card):
                    self.group_targets[cat] = default_target(info)
                card.target = self.group_targets[cat]
            self._update_card(card)
        self._rebuild_groups()
        self._refresh_actions()

    def remove_card(self, card: FileCard) -> None:
        if card.busy:
            return
        self.cards.remove(card)
        card.setParent(None)
        card.deleteLater()
        self._refresh_all()

    def clear(self) -> None:
        for card in [c for c in self.cards if not c.busy]:
            self.remove_card(card)

    # ================================================================= выбор формата

    def _target_fits(self, cat: Category, target: str, card: FileCard) -> bool:
        return any(target in group for group in targets_for(card.info).values())

    def _group_choices(self, cat: Category) -> tuple[dict[str, list[str]], list[FileCard]]:
        cards = [c for c in self.cards if c.info is not None and c.info.category == cat]
        if not cards:
            return {}, []
        groups = targets_for(cards[0].info)
        for c in cards[1:]:
            allowed = {t for g in targets_for(c.info).values() for t in g}
            groups = {name: [t for t in ts if t in allowed] for name, ts in groups.items()}
        return {k: v for k, v in groups.items() if v}, cards

    def _rebuild_groups(self) -> None:
        while self.groups_box.count():
            item = self.groups_box.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.group_rows.clear()
        analyzed = [c for c in self.cards if c.info is not None]
        if not self.manual:
            for cat in GROUP_LABELS:
                choices, cards = self._group_choices(cat)
                if not cards:
                    continue
                n = len(cards)
                row = GroupRow(GROUP_LABELS[cat], f"{n} {plural(n, 'файл', 'файла', 'файлов')}")
                sample = cards[:20]

                def reason(t, sample=sample):
                    for c in sample:
                        r = unavailable_reason(c.info, t)
                        if r:
                            return r
                    return None
                row.button.set_choices(choices, reason)
                row.button.set_current(self.group_targets.get(cat))
                row.button.chosen.connect(lambda t, cat=cat: self.set_group_target(cat, t))
                self.groups_box.addWidget(row)
                self.group_rows[cat] = row
        self.manual_hint.setVisible(self.manual and bool(analyzed))
        self.empty_hint.setVisible(not analyzed)

    def set_group_target(self, cat: Category, target: str) -> None:
        self.group_targets[cat] = target
        for card in self.cards:
            if card.info is not None and card.info.category == cat and not card.busy:
                card.target = target
                self._update_card(card)
        self._refresh_actions()

    def set_manual(self, manual: bool) -> None:
        self.manual = manual
        self.settings.setValue("manual", manual)
        for card in self.cards:
            card.set_manual(manual)
        if not manual:
            # «Одно для всех»: всем файлам группы — формат группы.
            for card in self.cards:
                if card.info is None or card.busy:
                    continue
                cat = card.info.category
                if cat not in self.group_targets or not self._target_fits(cat, self.group_targets[cat], card):
                    self.group_targets[cat] = card.target or default_target(card.info)
                card.target = self.group_targets[cat]
                self._update_card(card)
        self._rebuild_groups()

    def _on_card_target(self, card: FileCard, target: str) -> None:
        card.target = target
        self._update_card(card)
        self._refresh_actions()

    def _update_card(self, card: FileCard) -> None:
        """Пересчитывает предупреждения карточки под её формат и текущие настройки."""
        if card.info is None:
            return
        card.format_button.set_choices(targets_for(card.info),
                                       lambda t, info=card.info: unavailable_reason(info, t))
        if card.target is None:
            card.set_target(None, Notes(), "Для этого файла нет подходящих форматов")
            return
        try:
            notes = check(card.info, card.target, self.options(for_preview=True))
            card.set_target(card.target, notes, None)
        except (ConversionError, ToolMissing, RuntimeError, ValueError) as exc:
            card.set_target(card.target, Notes(), str(exc))

    # ================================================================= настройки

    def options(self, for_preview: bool = False) -> Options:
        use_gpu = self.gpu_check.isChecked() and (self.gpu_checked or not for_preview)
        opts = Options(use_gpu=use_gpu, force_reencode=self.force_check.isChecked())
        for field, combo in self.adv_combos.items():
            value = combo.currentData()
            if value is not None:
                setattr(opts, field, value)
        return opts

    def _options_changed(self, *_) -> None:
        for field, combo in self.adv_combos.items():
            self.settings.setValue(f"adv/{field}", combo.currentIndex())
        self.settings.setValue("adv/use_gpu", self.gpu_check.isChecked())
        self.settings.setValue("adv/force", self.force_check.isChecked())
        for card in self.cards:
            if not card.busy:
                self._update_card(card)
        self._update_adv_toggle()
        self._refresh_actions()

    def reset_advanced(self) -> None:
        for combo in self.adv_combos.values():
            combo.blockSignals(True)
            combo.setCurrentIndex(0)
            combo.blockSignals(False)
        self.gpu_check.blockSignals(True)
        self.gpu_check.setChecked(True)
        self.gpu_check.blockSignals(False)
        self.force_check.blockSignals(True)
        self.force_check.setChecked(False)
        self.force_check.blockSignals(False)
        self._options_changed()

    def toggle_advanced(self) -> None:
        self.adv_open = not self.adv_open
        self.settings.setValue("adv/open", self.adv_open)
        self._update_adv_toggle()

    def _update_adv_toggle(self) -> None:
        p = self.palette_
        self.adv_toggle.setIcon(_chevron(p.muted, self.adv_open))
        self.adv_body.setVisible(self.adv_open)
        changed = sum(1 for c in self.adv_combos.values() if c.currentIndex() != 0)
        changed += (not self.gpu_check.isChecked()) + self.force_check.isChecked()
        if changed:
            summary = f"Изменено настроек: {changed}. Остальное — автоматически."
        else:
            summary = "Авто: лучшее качество без лишнего перекодирования."
            if self.gpu_name:
                summary += f" Видео кодируется на видеокарте {self.gpu_name}."
        self.adv_summary.setText(summary)
        self.adv_summary.setVisible(not self.adv_open)

    def _on_gpu_ready(self, vendor) -> None:
        self.gpu_name = vendor
        self.gpu_checked = True
        if vendor:
            self.gpu_check.setText(f"Использовать видеокарту ({vendor})")
        else:
            self.gpu_check.setText("Использовать видеокарту (не найдена)")
            self.gpu_check.setEnabled(False)
        self._update_adv_toggle()
        for card in self.cards:
            if not card.busy:
                self._update_card(card)

    # ================================================================= сохранение

    def save(self) -> None:
        ready = [c for c in self.cards if c.ready]
        if not ready:
            return
        problems = [(c.path.name, c.target, c.notes.problems()) for c in ready if c.notes.problems()]
        if problems:
            dialog = WarningsDialog(self, self.palette_, problems, len(ready))
            if not dialog.exec():
                return

        start_dir = self.settings.value("dirs/save", str(ready[0].path.parent))
        destinations: dict[FileCard, Path] = {}
        if len(ready) == 1:
            card = ready[0]
            ext = output_extension(card.target)
            suggested = str(Path(start_dir) / f"{card.path.stem}.{ext}")
            path, _ = QFileDialog.getSaveFileName(self, "Сохранить как", suggested,
                                                  f"{target_name(card.target)} (*.{ext})")
            if not path:
                return
            dst = Path(path)
            if dst.suffix.lower() != f".{ext}":
                dst = dst.with_name(dst.name + f".{ext}")
            if dst.resolve() == card.path.resolve():
                QMessageBox.warning(self, "Converter", "Нельзя сохранить результат поверх исходного файла — "
                                                       "выберите другое имя или папку.")
                return
            destinations[card] = dst
            self.settings.setValue("dirs/save", str(dst.parent))
            policy = ConflictPolicy.REPLACE          # о замене уже спросило окно Windows
        else:
            folder = QFileDialog.getExistingDirectory(self, "Папка для результатов", start_dir)
            if not folder:
                return
            folder_path = Path(folder)
            self.settings.setValue("dirs/save", folder)
            taken: set[str] = set()
            for card in ready:
                dst = unique_path(folder_path / f"{card.path.stem}.{output_extension(card.target)}",
                                  taken, check_disk=False)
                taken.add(dst.name.lower())
                destinations[card] = dst
            conflicts = [d for d in destinations.values() if d.exists()]
            policy = ConflictPolicy.REPLACE
            if conflicts:
                dialog = ConflictDialog(self, self.palette_, [d.name for d in conflicts])
                if not dialog.exec() or dialog.policy is None:
                    return
                policy = dialog.policy
            if policy == ConflictPolicy.RENAME:
                taken = {d.name.lower() for d in destinations.values()}
                for card, dst in list(destinations.items()):
                    if dst.exists():
                        taken.discard(dst.name.lower())
                        new = unique_path(dst, taken, check_disk=True)
                        taken.add(new.name.lower())
                        destinations[card] = new

        opts = self.options()
        if self.batch and all(j.finished for j in self.batch):
            self.batch = []
        if not self.batch:
            self.batch_started = time.monotonic()
        self.batch_reported = False
        jobs = []
        for card, dst in destinations.items():
            job = Job(card.path, card.target, dst, replace(opts))
            job.info = card.info
            job.notes = card.notes
            if policy == ConflictPolicy.SKIP and dst.exists():
                job.status = Status.SKIPPED
            card.job = job
            self.cards_by_job[job.id] = card
            jobs.append(job)
            card.refresh()
        self.batch += jobs
        self.queue.submit_all(jobs)
        self.footer.show()
        self.footer_timer.start()
        if self.after_notify.isChecked():
            self._ensure_tray()
        self._update_footer()
        self._refresh_actions()

    # ================================================================= ход работы

    def _on_job_updated(self, job: Job) -> None:
        card = self.cards_by_job.get(job.id)
        if card is not None and card in self.cards:
            card.refresh()
        self._update_footer()
        if job.finished:
            self._refresh_actions()
        if self.batch and not self.batch_reported and all(j.finished for j in self.batch):
            self.batch_reported = True
            self._batch_finished()

    def _update_footer(self) -> None:
        if not self.batch:
            self.footer.hide()
            self.footer_timer.stop()
            return
        n = len(self.batch)
        finished = sum(1 for j in self.batch if j.finished)
        done = sum(1 for j in self.batch if j.status == Status.DONE)
        progress = sum(1.0 if j.finished else (j.progress or 0.0) for j in self.batch) / n
        self.total_bar.setValue(int(progress * 1000))
        self.done_label.setText(f"Готово {done} из {n}")
        if finished == n:
            failed = sum(1 for j in self.batch if j.status == Status.FAILED)
            self.eta_label.setText(f"Ошибок: {failed}" if failed else "Всё готово")
            self.footer_timer.stop()
            self.pause_button.hide()
            self.cancel_all_button.hide()
            return
        self.pause_button.show()
        self.cancel_all_button.show()
        elapsed = time.monotonic() - self.batch_started
        if self.queue.paused:
            self.eta_label.setText("Пауза")
        elif progress > 0.03 and elapsed > 3:
            left = elapsed * (1 - progress) / progress
            if left < 60:
                self.eta_label.setText("Осталось меньше минуты")
            else:
                minutes = round(left / 60)
                self.eta_label.setText(f"Осталось около {minutes} {plural(minutes, 'минуты', 'минут', 'минут')}"
                                       if minutes != 1 else "Осталось около минуты")
        else:
            self.eta_label.setText("Считаю время…")

    def toggle_pause(self) -> None:
        if self.queue.paused:
            self.queue.resume()
            self.pause_button.setText("Пауза")
        else:
            self.queue.pause()
            self.pause_button.setText("Продолжить")
        self.pause_button.setIcon(icons.icon("play" if self.queue.paused else "pause", self.palette_.text, 13))
        self._update_footer()

    def cancel_all(self) -> None:
        for job in self.batch:
            if not job.finished:
                self.queue.cancel(job)
        if self.queue.paused:
            self.toggle_pause()

    def _batch_finished(self) -> None:
        jobs = self.batch
        ok = [j for j in jobs if j.status == Status.DONE]
        failed = [j for j in jobs if j.status == Status.FAILED]
        if self.after_open.isChecked() and ok:
            folders = {j.outputs[0].parent for j in ok if j.outputs}
            if len(ok) == 1 and ok[0].outputs:
                reveal(ok[0].outputs[0])
            else:
                for folder in list(folders)[:3]:
                    open_folder(folder)
        if self.after_notify.isChecked():
            text = f"Готово: {len(ok)} из {len(jobs)}."
            if failed:
                text += f" Ошибок: {len(failed)}."
            self._notify(text, error=bool(failed))
        if self.after_sound.isChecked():
            play_sound(error=bool(failed))
        QApplication.alert(self)

    def _ensure_tray(self) -> None:
        """Значок в области уведомлений. Без него Windows не покажет всплывающее уведомление."""
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        if self.tray is None:
            self.tray = QSystemTrayIcon(self.windowIcon(), self)
            self.tray.setToolTip("Converter")
            self.tray.messageClicked.connect(self._bring_to_front)
            self.tray.activated.connect(lambda *_: self._bring_to_front())
        self.tray.setIcon(self.windowIcon())
        self.tray.show()

    def _notify(self, text: str, error: bool = False) -> None:
        self._ensure_tray()
        if self.tray is None:
            return
        # Небольшая пауза: если значок только что появился, Windows должна успеть его зарегистрировать.
        QTimer.singleShot(400, lambda: self.tray and self.tray.showMessage(
            "Converter", text, QSystemTrayIcon.Warning if error else QSystemTrayIcon.Information, 8000))
        QTimer.singleShot(30000, self._hide_tray)

    def _hide_tray(self) -> None:
        if self.tray is not None and not any(c.busy for c in self.cards):
            self.tray.hide()

    def _bring_to_front(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    # ================================================================= общее

    def _refresh_all(self) -> None:
        self.count_badge.setText(str(len(self.cards)))
        self.stack.setCurrentIndex(1 if self.cards else 0)
        self._rebuild_groups()
        self._refresh_actions()

    def _refresh_actions(self) -> None:
        ready = [c for c in self.cards if c.ready]
        self.save_button.setEnabled(bool(ready))
        n = len(ready)
        self.save_button.setText("Сохранить…" if n <= 1 else f"Сохранить {n} {plural(n, 'файл', 'файла', 'файлов')}…")
        self.clear_button.setEnabled(any(not c.busy for c in self.cards))
        self.count_badge.setText(str(len(self.cards)))
        self.stack.setCurrentIndex(1 if self.cards else 0)

    # --- перетаскивание
    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self.drop_zone.set_active(True)
            self.drop_strip.set_active(True)

    def dragLeaveEvent(self, event) -> None:
        self.drop_zone.set_active(False)
        self.drop_strip.set_active(False)

    def dropEvent(self, event) -> None:
        self.drop_zone.set_active(False)
        self.drop_strip.set_active(False)
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            event.acceptProposedAction()
            self.add_paths(paths)

    def closeEvent(self, event) -> None:
        busy = [c for c in self.cards if c.busy]
        if busy:
            answer = QMessageBox.question(
                self, "Converter",
                f"Ещё идёт конвертация ({len(busy)} {plural(len(busy), 'файл', 'файла', 'файлов')}). "
                "Остановить и закрыть программу? Незаконченные файлы не сохранятся.")
            if answer != QMessageBox.Yes:
                event.ignore()
                return
        self.settings.setValue("geometry", self.saveGeometry())
        self.queue.shutdown()
        self.pool.shutdown(wait=False, cancel_futures=True)
        if self.tray:
            self.tray.hide()
        event.accept()


# ================================================================= помощники

def _section(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("Section")
    return label


def _chevron(color: str, up: bool):
    from PySide6.QtGui import QIcon, QTransform
    pm = icons.pixmap("chevron", color, 12, 2.4)
    if up:
        pm = pm.transformed(QTransform().rotate(180))
    return QIcon(pm)


def reveal(path: Path) -> None:
    """Открыть Проводник и выделить файл."""
    if sys.platform == "win32":
        subprocess.Popen(["explorer", f"/select,{path}"])
    else:
        open_folder(path.parent)


def open_folder(folder: Path) -> None:
    if sys.platform == "win32":
        os.startfile(folder)
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))


def play_sound(error: bool = False) -> None:
    if sys.platform == "win32":
        try:
            import winsound
            winsound.MessageBeep(winsound.MB_ICONHAND if error else winsound.MB_OK)
            return
        except Exception:
            pass
    QApplication.beep()
