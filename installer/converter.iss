; Установщик Converter (Inno Setup 6).
; Собирается командой «py installer\build.py» — она сама подставляет пути и версию.

#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#ifndef DistDir
  #define DistDir "..\build\dist\Converter"
#endif
#ifndef StageDir
  #define StageDir "..\build\components"
#endif
#ifndef OutputDir
  #define OutputDir "..\build\output"
#endif
#ifndef IconFile
  #define IconFile "..\build\converter.ico"
#endif

#define AppName "Converter"
#define AppExe "Converter.exe"

[Setup]
; Постоянный идентификатор программы: по нему Windows понимает, что новая версия — обновление старой.
AppId={{BC4007AD-67B3-4B15-8FCF-C803BD94166E}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppName}
VersionInfoVersion={#AppVersion}
VersionInfoDescription=Установщик {#AppName}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=auto
; Спросить: установить для всех пользователей (нужны права администратора) или только для себя.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
WizardStyle=modern
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
OutputDir={#OutputDir}
OutputBaseFilename=Converter-Setup-{#AppVersion}
; Сжатие в отдельном 64-битном процессе: сам компилятор Inno Setup 32-битный
; и на больших файлах (FFmpeg, Qt) упирается в нехватку памяти.
Compression=lzma2/max
SolidCompression=yes
LZMAUseSeparateProcess=yes
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"

[Types]
Name: "full"; Description: "Полная установка (рекомендуется)"
Name: "custom"; Description: "Выборочная установка"; Flags: iscustom

[Components]
Name: "main"; Description: "Converter"; Types: full custom; Flags: fixed
Name: "ffmpeg"; Description: "Видео и звук (FFmpeg)"; Types: full custom
#ifdef WithExifTool
Name: "exiftool"; Description: "Полный перенос метаданных фото (ExifTool)"; Types: full
#endif
#ifdef WithPandoc
Name: "pandoc"; Description: "Markdown, HTML и электронные книги (Pandoc)"; Types: full
#endif
#ifdef WithLibRaw
Name: "libraw"; Description: "RAW-снимки с камер (LibRaw)"; Types: full
#endif
Name: "libreoffice"; Description: "Документы Word, Excel, PowerPoint (LibreOffice, скачивается, ~350 МБ)"; Types: full; Check: NeedLibreOffice

[Tasks]
Name: "desktopicon"; Description: "Создать значок на рабочем столе"; GroupDescription: "Дополнительно:"

[Files]
Source: "{#DistDir}\*"; DestDir: "{app}"; Components: main; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#StageDir}\ffmpeg\*"; DestDir: "{app}\bin"; Components: ffmpeg; Flags: ignoreversion recursesubdirs createallsubdirs
#ifdef WithExifTool
Source: "{#StageDir}\exiftool\*"; DestDir: "{app}\bin"; Components: exiftool; Flags: ignoreversion recursesubdirs createallsubdirs
#endif
#ifdef WithPandoc
Source: "{#StageDir}\pandoc\*"; DestDir: "{app}\bin"; Components: pandoc; Flags: ignoreversion recursesubdirs createallsubdirs
#endif
#ifdef WithLibRaw
Source: "{#StageDir}\libraw\*"; DestDir: "{app}\bin"; Components: libraw; Flags: ignoreversion recursesubdirs createallsubdirs
#endif

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\Удалить {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "Запустить {#AppName}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Кэш программы (проверка видеокарты, файлы оформления).
Type: filesandordirs; Name: "{localappdata}\Converter"

[Code]
function LibreOfficeInstalled: Boolean;
begin
  Result := RegKeyExists(HKLM64, 'SOFTWARE\LibreOffice\UNO\InstallPath') or
            RegKeyExists(HKLM32, 'SOFTWARE\LibreOffice\UNO\InstallPath') or
            RegKeyExists(HKCU, 'SOFTWARE\LibreOffice\UNO\InstallPath') or
            FileExists(ExpandConstant('{commonpf64}\LibreOffice\program\soffice.exe'));
end;

function NeedLibreOffice: Boolean;
begin
  Result := not LibreOfficeInstalled;
end;

// LibreOffice слишком большой, чтобы класть его в установщик. Его скачивает и ставит
// winget — встроенный установщик программ Windows: с официального источника и с проверкой
// контрольной суммы.
procedure InstallLibreOffice;
var
  ResultCode: Integer;
begin
  WizardForm.StatusLabel.Caption := 'Скачивается и устанавливается LibreOffice (около 350 МБ). Это может занять несколько минут…';
  WizardForm.FilenameLabel.Caption := '';
  WizardForm.ProgressGauge.Style := npbstMarquee;
  try
    if not Exec('winget.exe',
                'install -e --id TheDocumentFoundation.LibreOffice --silent --disable-interactivity ' +
                '--accept-package-agreements --accept-source-agreements',
                '', SW_HIDE, ewWaitUntilTerminated, ResultCode) then
      MsgBox('Не удалось запустить winget, поэтому LibreOffice не установлен.' + #13#10 + #13#10 +
             'Без него не будут работать документы Word, Excel и PowerPoint. Установите его вручную с сайта ' +
             'libreoffice.org — Converter найдёт его сам.', mbInformation, MB_OK)
    else if (ResultCode <> 0) and not LibreOfficeInstalled then
      MsgBox('LibreOffice установить не получилось (код ' + IntToStr(ResultCode) + ').' + #13#10 + #13#10 +
             'Проверьте подключение к интернету и установите его вручную с сайта libreoffice.org — ' +
             'Converter найдёт его сам.', mbInformation, MB_OK);
  finally
    WizardForm.ProgressGauge.Style := npbstNormal;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep = ssPostInstall) and WizardIsComponentSelected('libreoffice') and NeedLibreOffice then
    InstallLibreOffice;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
  begin
    if UninstallSilent or
       (MsgBox('Удалить также настройки Converter (тема, выбранные параметры)?', mbConfirmation, MB_YESNO) = IDYES) then
      RegDeleteKeyIncludingSubkeys(HKCU, 'Software\Converter');
  end;
end;
