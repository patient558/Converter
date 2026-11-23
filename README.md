# Converter

Программа для конвертации видео, звука, изображений и документов.

```
py app.py          окно программы
py run_cli.py …    то же из командной строки (для проверки)
```

## Установка (Windows)

```
cd путь\к\converter
py -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

Необязательные пакеты ставятся отдельно, по одному, — тогда ошибка одного не
остановит установку остальных:

```
pip install pdf2docx      PDF → Word
pip install rawpy         RAW-снимки
```

Если pip пишет «Building wheel … error», значит, для вашей версии Python ещё нет
готовой сборки этого пакета, и pip пытается собрать его из исходников (для этого
нужны компилятор и CMake). Ничего страшного: программа работает и без него, эти
форматы просто будут недоступны. Для RAW есть замена — `dcraw_emu.exe` (см. ниже).

## Внешние программы

Проще всего поставить через winget — программа найдёт их сама:

```
winget install -e --id Gyan.FFmpeg
winget install -e --id OliverBetz.ExifTool
winget install -e --id JohnMacFarlane.Pandoc
winget install -e --id TheDocumentFoundation.LibreOffice
```

Или вручную — положить в папку `bin` рядом с `run_cli.py`:

| Что | Откуда | Что положить в `bin` |
|---|---|---|
| FFmpeg — видео и звук | gyan.dev → FFmpeg Builds → *release full* | `ffmpeg.exe`, `ffprobe.exe` из папки `bin` архива |
| ExifTool — полные метаданные фото | exiftool.org → Windows Executable | `exiftool(-k).exe` **переименовать** в `exiftool.exe`, рядом — папку `exiftool_files` |
| Pandoc — Markdown, HTML, EPUB | pandoc.org → Installing → Windows (zip) | `pandoc.exe` |
| LibreOffice — документы, таблицы, презентации | libreoffice.org | ставится обычным установщиком, программа найдёт его сама |
| LibRaw — RAW-снимки, если не встал rawpy | libraw.org → Download → `LibRaw-…-Win64.zip` | `dcraw_emu.exe` и все `.dll` из папки `bin` архива |

## Проверка

```
py run_cli.py status                          что найдено, есть ли видеокарта
py run_cli.py info видео.mkv                  что внутри и куда можно сконвертировать
py run_cli.py check видео.mkv mp4             предупреждения без конвертации
py run_cli.py convert видео.mkv -o видео.mp4
py run_cli.py convert *.jpg --to webp --outdir готово
py run_cli.py convert видео.mp4 -o кадр.jpg --frame-time 12.5
py run_cli.py convert видео.mp4 -o видео.mp4 --force --vcodec hevc --width 1280
```

Все настройки: `py run_cli.py convert -h`.

## Установщик

```
winget install -e --id JRSoftware.InnoSetup     один раз: программа для сборки установщиков
py installer\build.py                          собрать build\output\Converter-Setup-<версия>.exe
```

Сборщик упаковывает программу вместе с Python, кладёт рядом FFmpeg, ExifTool и Pandoc
с этого компьютера. LibreOffice установщик скачивает сам через winget, если пользователь
оставил галочку.

Очистка компьютера от всего, что ставилось для разработки (исходный код остаётся,
установщик копируется на рабочий стол):

```
powershell -ExecutionPolicy Bypass -File installer\cleanup.ps1
```

## Устройство

```
app.py           запуск окна
installer/
  build.py       сборка установщика
  converter.iss  сценарий установщика (Inno Setup)
  cleanup.ps1    очистка после разработки
ui/
  main_window.py главное окно: файлы, форматы, настройки, сохранение, прогресс
  widgets.py     карточка файла, выбор формата, зона перетаскивания
  dialogs.py     предупреждения перед стартом, совпадение имён
  theme.py       три темы: тёмная, светлая, тёмно-синяя
  icons.py       иконки
  analysis.py    фоновый анализ файла и миниатюры
core/
  formats.py     какие форматы бывают и что каждый умеет хранить
  tools.py       поиск FFmpeg, ExifTool, Pandoc, LibreOffice и библиотек
  probe.py       анализ файла: потоки, кодеки, HDR, прозрачность, EXIF …
  hwaccel.py     проверка видеокарты (NVENC / Quick Sync / AMF) пробным кодированием
  options.py     необязательные настройки пользователя
  notes.py       предупреждения
  metadata.py    перенос метаданных через ExifTool
  converters/
    media.py     видео и звук: копирование потоков или перекодирование
    image.py     изображения: Pillow, метаданные, анимация
    document.py  документы: маршрут через LibreOffice / Pandoc / PyMuPDF
  engine.py      единая точка входа: цели, проверка, конвертация, атомарная запись
  jobs.py        очередь, параллельность, пауза, отмена, конфликты имён
```
