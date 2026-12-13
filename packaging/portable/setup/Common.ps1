# Общее для Install.ps1 и Uninstall.ps1.

# Вывод в UTF-8: Install.exe и Uninstall.exe читают его как UTF-8 и показывают в окне. Без этого кавычки «» и кириллица ломаются.
try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false } catch {}
$TaskName = 'antipererabotka'  # та же задача, что у install.ps1 проекта: включена может быть только одна установка

function Get-SetupLanguage([string]$Override) {
    # Язык сообщений выбирается так же, как приложение выбирает язык при первом запуске: язык интерфейса Windows, ru или uk, иначе en.
    # Get-UICulture здесь не подходит: в Windows PowerShell он не всегда совпадает с языком интерфейса Windows.
    if ($Override) { return $Override }
    try {
        Add-Type -Namespace Native -Name Kernel32 -ErrorAction Stop -MemberDefinition '[System.Runtime.InteropServices.DllImport("kernel32.dll")] public static extern ushort GetUserDefaultUILanguage();'
        switch ([Native.Kernel32]::GetUserDefaultUILanguage() -band 0x3FF) {
            0x19 { return 'ru' }
            0x22 { return 'uk' }
        }
    }
    catch {
        switch ((Get-UICulture).TwoLetterISOLanguageName) {
            'ru' { return 'ru' }
            'uk' { return 'uk' }
        }
    }
    return 'en'
}

function Get-AppProcess([string]$Path) {
    # Процессы приложения, запущенные именно из этого pythonw.exe: чужие pythonw.exe не трогаем.
    Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" |
        Where-Object { $_.ExecutablePath -and ($_.ExecutablePath -ieq $Path) }
}
