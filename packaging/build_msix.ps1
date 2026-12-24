<#
.SYNOPSIS
    Собирает MSIX-пакет антипереработки: dist\antipererabotka_<версия>_x64.msix.

.DESCRIPTION
    Ничего не устанавливает и не скачивает. Python берётся из установки, на которой сделана .venv, зависимости из .venv.
    Содержимое пакета остаётся в build\msix\layout: из этой папки пакет можно зарегистрировать без подписи
    (режим разработчика). Как установить, см. README.md, раздел «MSIX».

.PARAMETER Version
    Версия пакета из четырёх чисел. Чтобы обновить уже установленный пакет, увеличь третью часть, например до 1.0.4.0. Четвёртая часть должна оставаться 0.

.PARAMETER CertThumbprint
    Отпечаток сертификата подписи из Cert:\CurrentUser\My. Издатель пакета берётся из него. Без параметра пакет не подписан.

.PARAMETER IdentityName
    Identity Name из Partner Center, раздел «Идентификация продукта». По умолчанию antipererabotka: для проверки на своём компьютере этого достаточно.

.PARAMETER Publisher
    Издатель в виде CN=... Для Store — значение «Издатель» из Partner Center. Не используется, если задан -CertThumbprint.

.PARAMETER PublisherDisplayName
    Отображаемое имя издателя из Partner Center.

.PARAMETER LocalCheck
    Локальная проверка на своём компьютере: значения по умолчанию, пакет не для Store. Без этого параметра нужны значения из Partner Center: -IdentityName, -PublisherDisplayName и -Publisher или -CertThumbprint.

.EXAMPLE
    powershell -File .\packaging\build_msix.ps1 -LocalCheck

.EXAMPLE
    powershell -File .\packaging\build_msix.ps1 -IdentityName "<Identity Name из Partner Center>" -Publisher "<Издатель из Partner Center>" -PublisherDisplayName "<Отображаемое имя издателя из Partner Center>"
#>
[CmdletBinding()]
param(
    [ValidatePattern('^\d+\.\d+\.\d+\.\d+$')]
    [string]$Version = '1.0.3.0',
    [string]$CertThumbprint,
    [string]$IdentityName = 'antipererabotka',
    [string]$Publisher = "CN=antipererabotka",
    [string]$PublisherDisplayName = 'antipererabotka',
    [switch]$LocalCheck
)

# Значения по умолчанию годятся только для локальной проверки: для Store их задают явно из Partner Center.
if (-not $LocalCheck) {
    $StoreValues = $PSBoundParameters.ContainsKey('IdentityName') -and $PSBoundParameters.ContainsKey('PublisherDisplayName') -and
        ($CertThumbprint -or $PSBoundParameters.ContainsKey('Publisher'))
    if (-not $StoreValues) {
        throw 'Нужны значения из Partner Center: -IdentityName, -PublisherDisplayName и -Publisher (или -CertThumbprint). Для локальной проверки на своём компьютере добавь -LocalCheck.'
    }
}

$ErrorActionPreference = 'Stop'
if ($Version -notmatch '\.0$') {
    throw "Для Microsoft Store четвёртая часть версии должна быть 0, а получилось $Version."
}
$ProjectDir = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $ProjectDir '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $Python)) {
    throw "Не найден $Python. Создай .venv и установи зависимости: см. README.md."
}
$MakeAppx = Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin\10.*\x64\makeappx.exe" -ErrorAction SilentlyContinue |
    Sort-Object FullName -Descending | Select-Object -First 1
if (-not $MakeAppx) {
    throw 'Не найден makeappx.exe из Windows SDK.'
}

# С -CertThumbprint издатель берётся из сертификата, иначе из -Publisher.
if ($CertThumbprint) {
    $Publisher = (Get-Item -LiteralPath "Cert:\CurrentUser\My\$CertThumbprint").Subject
}

& $Python (Join-Path $PSScriptRoot 'build_layout.py') --version $Version --publisher $Publisher --name $IdentityName --publisher-display $PublisherDisplayName
if ($LASTEXITCODE -ne 0) { throw 'Папку пакета собрать не удалось.' }

$Layout = Join-Path $ProjectDir 'build\msix\layout'
$Package = Join-Path $ProjectDir "dist\antipererabotka_${Version}_x64.msix"
New-Item -ItemType Directory -Force (Split-Path -Parent $Package) | Out-Null
$log = & $MakeAppx.FullName pack /d $Layout /p $Package /o
if ($LASTEXITCODE -ne 0) {
    $log | Select-Object -Last 20 | Write-Output
    throw "makeappx не собрал пакет (код $LASTEXITCODE)."
}
if ($CertThumbprint) {
    & (Join-Path $MakeAppx.DirectoryName 'signtool.exe') sign /fd SHA256 /sha1 $CertThumbprint $Package
    if ($LASTEXITCODE -ne 0) { throw "signtool не подписал пакет (код $LASTEXITCODE)." }
}
$size = [math]::Round((Get-Item -LiteralPath $Package).Length / 1MB)
$signed = if ($CertThumbprint) { "подписан: $Publisher" } else { 'без подписи' }
Write-Output "Пакет: $Package ($size МБ, $signed)"
