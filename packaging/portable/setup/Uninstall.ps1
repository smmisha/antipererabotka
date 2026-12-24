<#
.SYNOPSIS
    Выключает автозапуск антипереработки и закрывает приложение.

.DESCRIPTION
    Запускается через Uninstall.exe. Удаляет задачу Планировщика заданий и закрывает процессы pythonw.exe из этой папки
    (и из папки, на которую указывала задача, если это такая же портативная сборка). Сама папка и данные в %LOCALAPPDATA%
    не трогаются. С параметром -Installer (его передаёт запись в «Параметры → Приложения») удаляются ещё запись там,
    ярлык в «Пуск» и папка программы; данные остаются. Параметр -WhatIf показывает, что будет сделано, и ничего не меняет.

.PARAMETER Language
    Язык сообщений: ru, uk или en. Без параметра берётся язык интерфейса Windows, как у приложения.

.PARAMETER Installer
    Удаление установленной программы из %LOCALAPPDATA%\Programs\Antipererabotka. Папку удаляет фоновый процесс,
    когда это окно закрыто и Windows отпустит файлы.
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [ValidateSet('ru', 'uk', 'en')]
    [string]$Language,
    [switch]$Installer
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
        gone = 'Антипереработка удалена. Настройки и журнал остались в {0}: удали их вручную, если не нужны.'
        fail = 'Не удалось выключить автозапуск:'
    }
    uk = @{
        what = 'Вимкнути автозапуск і закрити застосунок'
        removed = 'Автозапуск вимкнено.'
        none = 'Автозапуску немає, вимикати нічого.'
        stopped = 'Застосунок закрито.'
        data = 'Папку можна видалити. Налаштування і журнал залишилися в {0}: видали їх вручну, якщо не потрібні.'
        gone = 'Антипереробку видалено. Налаштування і журнал залишилися в {0}: видали їх вручну, якщо не потрібні.'
        fail = 'Не вдалося вимкнути автозапуск:'
    }
    en = @{
        what = 'Turn autostart off and close the app'
        removed = 'Autostart is off.'
        none = 'There is no autostart to turn off.'
        stopped = 'The app was closed.'
        data = 'You can delete this folder. Settings and the journal remain in {0}; delete them by hand if you do not need them.'
        gone = 'Antipererabotka is removed. Settings and the journal remain in {0}; delete them by hand if you do not need them.'
        fail = 'Could not turn autostart off:'
    }
}[(Get-SetupLanguage $Language)]
$DataDir = Join-Path $env:LOCALAPPDATA 'antipererabotka'
$UninstallKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Antipererabotka'

$task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
$programs = @($Pythonw)
if ($task -and $task.Actions) {
    $program = [string]$task.Actions[0].Execute
    # Задача могла остаться от папки, которую потом перенесли: закрываем и то, что она запустила.
    if ($program -match '\\python\\pythonw\.exe$' -and $programs -notcontains $program) { $programs += $program }
}

# Папку удаляем, только если это установленная программа: %LOCALAPPDATA%\Programs\Antipererabotka.
$installed = ($Installer) -and ((Split-Path -Leaf $Root) -eq 'Antipererabotka') -and ((Split-Path -Leaf (Split-Path -Parent $Root)) -eq 'Programs')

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
        if ($Installer) {
            Remove-Item -LiteralPath $UninstallKey -Recurse -ErrorAction SilentlyContinue
            $startMenu = [Environment]::GetFolderPath('Programs')
            foreach ($name in 'Антипереработка', 'Антипереробка', 'Antipererabotka') {
                Remove-Item -LiteralPath (Join-Path $startMenu "$name.lnk") -ErrorAction SilentlyContinue
            }
        }
        if ($installed) {
            # Uninstall.exe сейчас идёт из этой папки и держит файлы. Фоновый процесс повторяет удаление, пока Windows не отпустит.
            # Его создаёт WMI, а не Start-Process: процесс WMI не попадает в задание (job) Uninstall.exe и не гибнет вместе с ним.
            $target = $Root.Replace("'", "''")
            $script = "for (`$i = 0; `$i -lt 900 -and (Test-Path -LiteralPath '$target'); `$i++) { try { Remove-Item -LiteralPath '$target' -Recurse -Force -ErrorAction Stop } catch { Start-Sleep -Seconds 2 } }"
            $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($script))
            $created = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = "powershell.exe -NoProfile -WindowStyle Hidden -EncodedCommand $encoded" }
            if ($created.ReturnValue -ne 0) {
                Start-Process -FilePath 'powershell.exe' -ArgumentList @('-NoProfile', '-WindowStyle', 'Hidden', '-EncodedCommand', $encoded) -WindowStyle Hidden
            }
        }
    }
    catch {
        Write-Host "$($M.fail) $($_.Exception.Message)" -ForegroundColor Red
        exit 1
    }
    if ($installed) { Write-Host ($M.gone -f $DataDir) } else { Write-Host ($M.data -f $DataDir) }
}
