<#
.SYNOPSIS
    Включает автозапуск антипереработки из этой папки и сразу запускает приложение.

.DESCRIPTION
    Запускается через Install.exe. Права администратора не нужны: задача Планировщика заданий создаётся для текущего
    пользователя (при входе в систему и затем каждые 5 минут), так же как в install.ps1 проекта. Данные в %LOCALAPPDATA% не трогаются.
    Перед включением проверяет, что папка распакована целиком, что сейчас не ночь и что приложение вообще запускается.
    Параметр -WhatIf показывает, что будет сделано, и ничего не меняет.

.PARAMETER AllowNight
    Не отказывать ночью (с {{REPORT}} до {{MORNING}}). Приложение сразу заблокирует экран до утра.

.PARAMETER Installer
    Запуск из установщика (один exe, antipererabotka_setup_<версия>_x64.exe): папку пользователь не выбирал, поэтому итог без просьбы не трогать её и ярлык в «Пуск».

.PARAMETER Language
    Язык сообщений: ru, uk или en. Без параметра берётся язык интерфейса Windows, как у приложения.
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [switch]$AllowNight,
    [switch]$Installer,
    [ValidateSet('ru', 'uk', 'en')]
    [string]$Language
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'Common.ps1')
$Root = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Root 'python\python.exe'
$Pythonw = Join-Path $Root 'python\pythonw.exe'

$M = @{
    ru = @{
        broken = 'Папка неполная: не найден python\pythonw.exe. Распакуй архив целиком (правый щелчок по архиву, «Извлечь всё…») и запусти Install.exe из новой папки.'
        temp = 'Install.exe запущен из архива или из временной папки. Распакуй архив целиком (правый щелчок по архиву, «Извлечь всё…») в постоянную папку и запусти Install.exe оттуда.'
        night = 'Сейчас ночное время (с {0} до {1}): приложение сразу заблокирует экран до утра. Установи днём, после {1}.'
        check = 'Приложение не запускается на этом компьютере. Причина:'
        replaced = 'Прежний автозапуск заменён (был: {0}).'
        what = 'Включить автозапуск и запустить приложение'
        fail = 'Не удалось включить автозапуск:'
        doneInstaller = 'Готово. Автозапуск включён, приложение запущено. Значок появится в трее (стрелка «^» на панели задач). Настройки открываются из значка в трее. Удалить: «Параметры» → «Приложения» → «Антипереработка».'
        shortcut = 'Антипереработка'
        noshortcut = 'Ярлык в «Пуск» не создан. Приложение от этого работает.'
        done = 'Готово. Автозапуск включён, приложение запущено. Значок появится в трее (стрелка «^» на панели задач). Не перемещай и не удаляй эту папку: если переносишь, запусти Install.exe заново.'
        notrunning = 'Автозапуск включён, но приложение пока не видно среди процессов. Если значка в трее нет, смотри error.log в {0} и README.txt.'
    }
    uk = @{
        broken = 'Папка неповна: не знайдено python\pythonw.exe. Розпакуй архів повністю (права кнопка на архіві, «Видобути все…») і запусти Install.exe з нової папки.'
        temp = 'Install.exe запущено з архіву або з тимчасової папки. Розпакуй архів повністю (права кнопка на архіві, «Видобути все…») у постійну папку і запусти Install.exe звідти.'
        night = 'Зараз нічний час (з {0} до {1}): застосунок одразу заблокує екран до ранку. Встановлюй вдень, після {1}.'
        check = 'Застосунок не запускається на цьому комп''ютері. Причина:'
        replaced = 'Попередній автозапуск замінено (був: {0}).'
        what = 'Увімкнути автозапуск і запустити застосунок'
        fail = 'Не вдалося увімкнути автозапуск:'
        doneInstaller = 'Готово. Автозапуск увімкнено, застосунок запущено. Значок з''явиться в треї (стрілка «^» на панелі завдань). Налаштування відкриваються зі значка в треї. Видалити: «Параметри» → «Застосунки» → «Антипереробка».'
        shortcut = 'Антипереробка'
        noshortcut = 'Ярлик у «Пуск» не створено. Застосунок від цього працює.'
        done = 'Готово. Автозапуск увімкнено, застосунок запущено. Значок з''явиться в треї (стрілка «^» на панелі завдань). Не переміщуй і не видаляй цю папку: якщо переносиш, запусти Install.exe знову.'
        notrunning = 'Автозапуск увімкнено, але застосунок поки не видно серед процесів. Якщо значка в треї немає, дивись error.log у {0} і README.txt.'
    }
    en = @{
        broken = 'The folder is incomplete: python\pythonw.exe is missing. Extract the whole archive (right-click it, Extract All...) and run Install.exe from the new folder.'
        temp = 'Install.exe was started from inside the archive or from a temporary folder. Extract the whole archive (right-click it, Extract All...) to a permanent folder and run Install.exe from there.'
        night = 'It is night now (from {0} to {1}): the app would lock the screen until morning at once. Install during the day, after {1}.'
        check = 'The app cannot start on this computer. Reason:'
        replaced = 'The previous autostart was replaced (it was: {0}).'
        what = 'Turn autostart on and start the app'
        fail = 'Could not turn autostart on:'
        doneInstaller = 'Done. Autostart is on and the app is running. Its icon is in the tray (the ^ arrow on the taskbar). Open the settings from the tray icon. To remove it: Settings → Apps → Antipererabotka.'
        shortcut = 'Antipererabotka'
        noshortcut = 'The Start menu shortcut was not created. The app works without it.'
        done = 'Done. Autostart is on and the app is running. Its icon is in the tray (the ^ arrow on the taskbar). Do not move or delete this folder; if you move it, run Install.exe again.'
        notrunning = 'Autostart is on, but the app is not among the processes yet. If there is no tray icon, see error.log in {0} and README.txt.'
    }
}[(Get-SetupLanguage $Language)]
$DataDir = Join-Path $env:LOCALAPPDATA 'antipererabotka'

function Stop-Setup([string]$Message) {
    Write-Host $Message -ForegroundColor Red
    exit 1
}

function Get-Minutes([string]$Time) {
    $part = $Time.Split(':')
    [int]$part[0] * 60 + [int]$part[1]
}

function New-AppShortcut([string]$Path, [string]$Target, [string]$Arguments, [string]$WorkingDirectory, [string]$Icon) {
    $link = (New-Object -ComObject WScript.Shell).CreateShortcut($Path)
    $link.TargetPath = $Target
    $link.Arguments = $Arguments
    $link.WorkingDirectory = $WorkingDirectory
    $link.IconLocation = "$Icon,0"
    $link.Save()
}

# 1. Папка распакована целиком и это не окно архива и не временная папка.
if (-not ((Test-Path -LiteralPath $Python) -and (Test-Path -LiteralPath $Pythonw))) { Stop-Setup $M.broken }
$temp = (Get-Item -LiteralPath $env:TEMP).FullName.TrimEnd('\') + '\'
if ($Root -match '\.zip(\\|$)' -or $Root.StartsWith($temp, [StringComparison]::OrdinalIgnoreCase)) { Stop-Setup $M.temp }

# 2. Ночью не ставим: приложение сразу закроет экран до утра, а ключа на флешке ещё нет. Время по умолчанию из app/config.py.
$from = Get-Minutes '{{REPORT}}'
$to = Get-Minutes '{{MORNING}}'
$now = (Get-Date).Hour * 60 + (Get-Date).Minute
if ($from -le $to) { $night = ($now -ge $from) -and ($now -lt $to) } else { $night = ($now -ge $from) -or ($now -lt $to) }
if ($night -and -not $AllowNight) { Stop-Setup ($M.night -f '{{REPORT}}', '{{MORNING}}') }

# 3. Приложение запускается: импорт того же, что при старте. Без этого сбой pythonw.exe (нет окна консоли) остался бы незаметным.
$previous = $ErrorActionPreference
$ErrorActionPreference = 'Continue'  # иначе Windows PowerShell 5.1 превращает stderr программы в ошибку скрипта
$output = & $Python -X utf8 -c 'import app.runtime' 2>&1 | ForEach-Object { "$_" }
$exitCode = $LASTEXITCODE
$ErrorActionPreference = $previous
if ($exitCode -ne 0) {
    Write-Host $M.check -ForegroundColor Red
    $output | Select-Object -Last 8 | ForEach-Object { Write-Host "  $_" }
    exit 1
}

# 4. Прежняя задача (другая папка, прежняя версия): заменяем и закрываем то, что она запустила.
$old = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
$oldProgram = ''
if ($old -and $old.Actions) { $oldProgram = [string]$old.Actions[0].Execute }
$replaced = $oldProgram -and ($oldProgram -ine $Pythonw)

$action = New-ScheduledTaskAction -Execute $Pythonw -Argument '-m app' -WorkingDirectory $Root
$user = "$env:USERDOMAIN\$env:USERNAME"
$triggers = @(
    New-ScheduledTaskTrigger -AtLogOn -User $user
    New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration (New-TimeSpan -Days 3650)
)
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Seconds 0)
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited

if ($PSCmdlet.ShouldProcess($TaskName, $M.what)) {
    try {
        if ($replaced) {
            Write-Host ($M.replaced -f $oldProgram)
            # Закрываем только то, что похоже на прежнюю портативную сборку: чужой Python (например, .venv) не трогаем.
            if ($oldProgram -match '\\python\\pythonw\.exe$') {
                Get-AppProcess $oldProgram | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
            }
        }
        Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $triggers -Settings $settings -Principal $principal `
            -Description 'Антипереработка: блокировка экрана для воды и сна. Выключается через Uninstall.exe.' -Force | Out-Null
        Start-ScheduledTask -TaskName $TaskName
    }
    catch {
        Write-Host "$($M.fail) $($_.Exception.Message)" -ForegroundColor Red
        exit 1
    }
    if ($Installer) {
        try {
            New-AppShortcut (Join-Path ([Environment]::GetFolderPath('Programs')) ($M.shortcut + '.lnk')) $Pythonw '-m app' $Root (Join-Path $Root 'Install.exe')
        }
        catch { Write-Host "$($M.noshortcut) $($_.Exception.Message)" -ForegroundColor Yellow }
    }
    $deadline = (Get-Date).AddSeconds(20)
    do {
        Start-Sleep -Milliseconds 500
        $running = @(Get-AppProcess $Pythonw).Count -gt 0
    } until ($running -or ((Get-Date) -gt $deadline))
    $done = if ($Installer) { $M.doneInstaller } else { $M.done }
    if ($running) { Write-Host $done -ForegroundColor Green }
    else { Write-Host ($M.notrunning -f $DataDir) -ForegroundColor Yellow }
}
