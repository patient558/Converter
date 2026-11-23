# Полная очистка компьютера от всего, что ставилось для разработки Converter.
# Исходный код проекта НЕ удаляется. Готовый установщик копируется на рабочий стол.
#
# Запуск из папки проекта:
#   powershell -ExecutionPolicy Bypass -File installer\cleanup.ps1

$ErrorActionPreference = "Continue"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$Project = Split-Path -Parent $PSScriptRoot
$Desktop = [Environment]::GetFolderPath("Desktop")

$WingetIds = @(
    @{ Id = "Gyan.FFmpeg";                        Name = "FFmpeg" },
    @{ Id = "OliverBetz.ExifTool";                Name = "ExifTool" },
    @{ Id = "JohnMacFarlane.Pandoc";              Name = "Pandoc" },
    @{ Id = "TheDocumentFoundation.LibreOffice";  Name = "LibreOffice" },
    @{ Id = "JRSoftware.InnoSetup";               Name = "Inno Setup" }
)

function Title($text) { Write-Host ""; Write-Host "== $text" -ForegroundColor Cyan }
function Ok($text)    { Write-Host "   ✓ $text" -ForegroundColor Green }
function Info($text)  { Write-Host "   · $text" }
function Warn($text)  { Write-Host "   ! $text" -ForegroundColor Yellow }

Write-Host ""
Write-Host "Очистка после разработки Converter" -ForegroundColor White
Write-Host "Проект: $Project"
Write-Host ""
Write-Host "Будет сделано:"
Write-Host "  1. Готовый установщик скопирован на рабочий стол."
Write-Host "  2. Удалены все Python-библиотеки (PySide6, Pillow, PyMuPDF, PyInstaller и др.) и кэш pip."
Write-Host "  3. Через winget удалены: FFmpeg, ExifTool, Pandoc, LibreOffice, Inno Setup."
Write-Host "  4. Удалены: папка build в проекте, кэш Python (__pycache__),"
Write-Host "     кэш и настройки Converter (%LOCALAPPDATA%\Converter, реестр HKCU\Software\Converter)."
Write-Host "  5. По желанию — сам Python."
Write-Host ""
Write-Host "Исходный код (core, ui, installer, app.py и т.д.) останется." -ForegroundColor Green
Write-Host ""
$answer = Read-Host "Продолжить? Введите ДА"
if ($answer -ne "ДА") { Write-Host "Отменено, ничего не изменено."; exit 0 }

# ---------- 1. установщик — в безопасное место
Title "Установщик"
$setup = Get-ChildItem -Path (Join-Path $Project "build\output") -Filter "Converter-Setup-*.exe" -ErrorAction SilentlyContinue |
         Sort-Object LastWriteTime -Descending | Select-Object -First 1
if ($null -eq $setup) {
    Warn "Установщик не найден в build\output. Сначала соберите его: py installer\build.py"
    $go = Read-Host "Всё равно продолжить очистку без установщика? Введите ДА"
    if ($go -ne "ДА") { Write-Host "Отменено."; exit 0 }
} else {
    Copy-Item $setup.FullName -Destination $Desktop -Force
    Ok "Скопирован: $(Join-Path $Desktop $setup.Name)"
}

# ---------- 2. Python-библиотеки
Title "Python-библиотеки"
$py = Get-Command py -ErrorAction SilentlyContinue
if ($null -eq $py) {
    Info "Команда py не найдена — пропускаю."
} else {
    & py -m pip cache purge 2>$null | Out-Null
    Ok "Кэш pip очищен"
    $list = Join-Path $env:TEMP "converter-packages.txt"
    & py -m pip freeze 2>$null | Where-Object { $_ -and ($_ -notmatch "^-e ") } | Set-Content -Path $list -Encoding utf8
    $count = (Get-Content $list -ErrorAction SilentlyContinue | Measure-Object).Count
    if ($count -gt 0) {
        Info "Удаляю пакетов: $count"
        & py -m pip uninstall -y -r $list 2>&1 | Out-Null
        Ok "Библиотеки удалены"
    } else {
        Info "Библиотек нет"
    }
    Remove-Item $list -ErrorAction SilentlyContinue
}

# ---------- 3. программы, поставленные через winget
Title "Программы (winget)"
$winget = Get-Command winget -ErrorAction SilentlyContinue
if ($null -eq $winget) {
    Warn "winget не найден — удалите FFmpeg, ExifTool, Pandoc, LibreOffice и Inno Setup вручную через «Приложения»."
} else {
    foreach ($app in $WingetIds) {
        $installed = winget list -e --id $app.Id --accept-source-agreements --disable-interactivity 2>$null |
                     Select-String -SimpleMatch $app.Id
        if ($installed) {
            Info "Удаляю $($app.Name)… (для LibreOffice Windows может спросить разрешение)"
            winget uninstall -e --id $app.Id --silent --accept-source-agreements --disable-interactivity | Out-Null
            if ($LASTEXITCODE -eq 0) { Ok "$($app.Name) удалён" } else { Warn "$($app.Name): winget вернул код $LASTEXITCODE — проверьте вручную в «Приложениях»" }
        } else {
            Info "$($app.Name) не установлен"
        }
    }
}

# ---------- 4. файлы сборки, кэш, настройки
Title "Файлы сборки, кэш и настройки"
$build = Join-Path $Project "build"
if (Test-Path $build) { Remove-Item $build -Recurse -Force -ErrorAction SilentlyContinue; Ok "Удалена папка build" }
Get-ChildItem -Path $Project -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue |
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
Ok "Удалён кэш Python (__pycache__)"
$data = Join-Path $env:LOCALAPPDATA "Converter"
if (Test-Path $data) { Remove-Item $data -Recurse -Force -ErrorAction SilentlyContinue; Ok "Удалена папка $data" }
if (Test-Path "HKCU:\Software\Converter") {
    Remove-Item "HKCU:\Software\Converter" -Recurse -Force -ErrorAction SilentlyContinue
    Ok "Удалены настройки в реестре"
}

# ---------- 5. Python
Title "Python"
$removePy = Read-Host "Удалить и сам Python 3.15? Для установки Converter он не нужен, но без него не получится снова собрать программу. [д/Н]"
if ($removePy -eq "д" -or $removePy -eq "Д") {
    & py uninstall --yes 3.15 2>&1 | Out-Host
    if ($LASTEXITCODE -eq 0) {
        Ok "Python 3.15 удалён"
        Info "Сам «Python install manager» при желании удаляется в Параметры → Приложения."
    } else {
        Warn "Автоматически не получилось. Удалите Python в Параметры → Приложения → Установленные приложения."
    }
} else {
    Info "Python оставлен"
}

# ---------- проверка
Title "Проверка"
$clean = $true
foreach ($cmd in @("ffmpeg", "ffprobe", "exiftool", "pandoc")) {
    if (Get-Command $cmd -ErrorAction SilentlyContinue) { Warn "$cmd всё ещё доступен: $((Get-Command $cmd).Source)"; $clean = $false }
}
foreach ($dir in @("$env:LOCALAPPDATA\Microsoft\WinGet\Packages", "$env:ProgramFiles\LibreOffice")) {
    $left = Get-ChildItem $dir -ErrorAction SilentlyContinue | Where-Object { $_.Name -match "FFmpeg|LibreOffice|program" }
    if ($left -and $dir -like "*LibreOffice*") { Warn "Осталась папка $dir"; $clean = $false }
    if ($left -and $dir -like "*WinGet*") { Warn "Остались файлы winget для FFmpeg в $dir"; $clean = $false }
}
if ($clean) {
    Write-Host ""
    Write-Host "Готово: всё, что ставилось для разработки, удалено." -ForegroundColor Green
} else {
    Write-Host ""
    Write-Host "Почти готово: кое-что осталось (см. предупреждения выше). Перезагрузите компьютер и проверьте ещё раз." -ForegroundColor Yellow
}
Write-Host "Дальше: перезагрузите компьютер и запустите установщик с рабочего стола."
Write-Host ""
Read-Host "Нажмите Enter, чтобы закрыть"
