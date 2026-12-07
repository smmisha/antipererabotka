<#
.SYNOPSIS
    Выключает автозапуск антипереработки и закрывает приложение.

.DESCRIPTION
    Запускается через Uninstall.cmd. Удаляет задачу Планировщика заданий и закрывает процессы pythonw.exe из этой папки
    (и из папки, на которую указывала задача, если это такая же портативная сборка). Сама папка и данные в %LOCALAPPDATA%
    не трогаются. Параметр -WhatIf показывает, что будет сделано, и ничего не меняет.

.PARAMETER Language
    Язык сообщений: ru, uk или en. Без параметра берётся язык интерфейса Windows, как у приложения.
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [ValidateSet('ru', 'uk', 'en')]
    [string]$Language
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'Common.ps1')
$Root = Split-Path -Parent $PSScriptRoot
$Pythonw = Join-Path $Root 'python\pythonw.exe'

$M = @{
    ru = @{
        what = 'Выключить автозапуск и закрыть приложение'
        removed = 'Автозапуск выключен.'
        none = 'Автозапуска нет, выключать нечего.'
        stopped = 'Приложение закрыто.'
        data = 'Папку можно удалить. Настройки и журнал остались в {0}: удали их вручную, если не нужны.'
        fail = 'Не удалось выключить автозапуск:'
    }
    uk = @{
        what = 'Вимкнути автозапуск і закрити застосунок'
        removed = 'Автозапуск вимкнено.'
        none = 'Автозапуску немає, вимикати нічого.'
        stopped = 'Застосунок закрито.'
        data = 'Папку можна видалити. Налаштування і журнал залишилися в {0}: видали їх вручну, якщо не потрібні.'
        fail = 'Не вдалося вимкнути автозапуск:'
    }
    en = @{
        what = 'Turn autostart off and close the app'
        removed = 'Autostart is off.'
        none = 'There is no autostart to turn off.'
        stopped = 'The app was closed.'
        data = 'You can delete this folder. Settings and the journal remain in {0}; delete them by hand if you do not need them.'
        fail = 'Could not turn autostart off:'
    }
}[(Get-SetupLanguage $Language)]
$DataDir = Join-Path $env:LOCALAPPDATA 'antipererabotka'

$task =Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
$programs = @($Pythonw)
if ($task -and $task.Actions) {
    $program = [string]$task.Actions[0].Execute
    # Задача могла остаться от папки, которую потом перенесли: закрываем и то, что она запустила.
    if ($program -match '\\python\\pythonw\.exe$' -and $programs -notcontains $program) { $programs += $program }
}

if ($PSCmdlet.ShouldProcess($TaskName, $M.what)) {
    try {
        if ($task) {
            Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false  # сначала задача, иначе она поднимет приложение снова
            Write-Host $M.removed -ForegroundColor Green
        }
        else {
            Write-Host $M.none
        }
        $found = @($programs | ForEach-Object { Get-AppProcess $_ })
        if ($found.Count -gt 0) {
            $found | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
            Write-Host $M.stopped -ForegroundColor Green
        }
    }
    catch {
        Write-Host "$($M.fail) $($_.Exception.Message)" -ForegroundColor Red
        exit 1
    }
    Write-Host ($M.data -f $DataDir)
}
