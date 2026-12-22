// Установщик антипереработки: один exe. Внутри — портативная сборка (zip, ресурс payload.zip), её кладёт packaging/build_portable.py.
// Порядок: распаковка во временную папку рядом (старая копия продолжает работать), проверка setup\Install.ps1 -WhatIf
// (запуск Python), остановка старой копии под мьютексом приложения (задачу не выключаем), замена папки (старая переименовывается и возвращается, если замена не удалась), Install.exe -Installer (задача Планировщика, запуск, ярлык).
// Запись в «Параметры → Приложения» (HKCU) нужна, чтобы программу можно было удалить, не находя папку.
// /extract <папка>: только распаковать в пустую или новую папку, без окон и без изменений в системе; в непустой папке отказывает и ничего не удаляет. Нужно для проверки сборки. Любой другой аргумент: сообщение и код 2, установка не запускается.
// Права администратора не нужны. Компилируется csc.exe из .NET Framework (он есть в Windows). Код на C# 5.

using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

internal sealed class Refused : Exception
{
    public Refused(string message) : base(message) { }
}

internal static class Setup
{
    private const string Payload = "payload.zip";
    private const string ZipFolder = "antipererabotka";
    private const string MutexName = @"Local\antipererabotka-setup";
    private const string AppMutexName = @"Local\antipererabotka-main";  // мьютекс приложения (app/__main__.py, MUTEX_NORMAL): пока он занят, запуск приложения выходит сам
    private const string UninstallKey = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\Antipererabotka";

    private static volatile bool installing = true;

    [DllImport("kernel32.dll")]
    private static extern ushort GetUserDefaultUILanguage();

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool AttachConsole(int processId);

    private static readonly string Lang = PickLanguage();

    // Тот же выбор языка, что у launcher.py и приложения: ru, uk или en.
    private static string PickLanguage()
    {
        switch (GetUserDefaultUILanguage() & 0x3FF)
        {
            case 0x19: return "ru";
            case 0x22: return "uk";
            default: return "en";
        }
    }

    private static string Pick(string ru, string uk, string en)
    {
        if (Lang == "ru") return ru;
        if (Lang == "uk") return uk;
        return en;
    }

    private static string Title
    {
        get { return Pick("Антипереработка", "Антипереробка", "Antipererabotka"); }
    }

    private static string Working
    {
        get
        {
            return Pick(
                "Устанавливаю антипереработку. Это займёт около минуты.",
                "Встановлюю антипереробку. Це триває близько хвилини.",
                "Installing Antipererabotka. This takes about a minute.");
        }
    }

    private static string Busy
    {
        get
        {
            return Pick(
                "Установка уже идёт в другом окне.",
                "Встановлення вже триває в іншому вікні.",
                "The installation is already running in another window.");
        }
    }

    private static string Failed(string reason)
    {
        return Pick("Не удалось установить: ", "Не вдалося встановити: ", "Could not install: ")
            + reason + "\n\n"
            + Pick("Подожди минуту и запусти установщик ещё раз. Если не помогло, перезагрузи компьютер и запусти снова.",
                   "Зачекай хвилину і запусти інсталятор ще раз. Якщо не допомогло, перезавантаж комп'ютер і запусти знову.",
                   "Wait a minute and run the installer again. If that does not help, restart the computer and run it again.");
    }

    [STAThread]
    private static int Main(string[] args)
    {
        if (args.Length > 0)
        {
            // Любой аргумент — командный режим: окно установки открывается только без аргументов.
            AttachConsole(-1);  // exe собран без консоли: выводим в консоль, из которой его запустили
            return ExtractOnly(args);  // /extract <папка>; всё остальное: сообщение и код 2, установка не запускается
        }

        bool first;
        using (Mutex once = new Mutex(true, MutexName, out first))
        {
            if (!first)
            {
                MessageBox.Show(Busy, Title, MessageBoxButtons.OK, MessageBoxIcon.Information);
                return 1;
            }
            return Run(InstallDir());
        }
    }

    // /extract <папка>: только распаковка для проверки сборки, без окон и без установки. Пишет только в пустую или новую папку.
    private static int ExtractOnly(string[] args)
    {
        try
        {
            if (args.Length != 2 || !args[0].Equals("/extract", StringComparison.OrdinalIgnoreCase))
            {
                Console.Error.WriteLine("usage: antipererabotka_setup_<version>_x64.exe /extract <folder>");
                Console.Error.WriteLine("got: " + string.Join(" ", args));  // из Git Bash здесь видно переписанный путь вместо /extract
                return 2;
            }
            if (HasFiles(args[1]))
            {
                // Сообщения для консоли на английском; текст системных исключений выводится как есть.
                Console.Error.WriteLine("Target folder is not empty, nothing was changed: " + args[1]);
                Console.Error.WriteLine("/extract unpacks only into an empty or new folder.");
                return 2;
            }
            Extract(args[1]);
            return 0;
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine("Extract failed: " + ex.Message);
            return 1;
        }
    }

    private static string InstallDir()
    {
        string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        return Path.Combine(local, "Programs", "Antipererabotka");
    }

    private static Form MakeWindow()
    {
        Form window = new Form();
        window.Text = Title;
        window.ClientSize = new Size(440, 90);
        window.FormBorderStyle = FormBorderStyle.FixedDialog;
        window.StartPosition = FormStartPosition.CenterScreen;
        window.ControlBox = false;
        Label text = new Label();
        text.Text = Working;
        text.Dock = DockStyle.Fill;
        text.TextAlign = ContentAlignment.MiddleCenter;
        window.Controls.Add(text);
        return window;
    }

    // Окно с надписью, пока идёт установка. Результат показывает сам Install.exe (его окно), поэтому после установки окно закрываем.
    private static int Run(string dir)
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        int code = 1;
        string error = null;
        bool refused = false;
        using (Form window = MakeWindow())
        {
            window.FormClosing += delegate(object sender, FormClosingEventArgs e)
            {
                if (installing) e.Cancel = true;  // закрыть окно посреди установки нельзя
            };
            Thread worker = new Thread(delegate()
            {
                try
                {
                    code = Install(dir);
                }
                catch (Refused ex)
                {
                    error = ex.Message;
                    refused = true;
                    code = 1;
                }
                catch (Exception ex)
                {
                    error = ex.Message;
                    code = 1;
                }
                installing = false;
                window.BeginInvoke(new Action(window.Close));
            });
            worker.IsBackground = true;
            window.Shown += delegate { worker.Start(); };
            Application.Run(window);
        }
        if (error != null)
        {
            if (refused)
            {
                MessageBox.Show(error, Title, MessageBoxButtons.OK, MessageBoxIcon.Warning);
            }
            else
            {
                MessageBox.Show(Failed(error), Title, MessageBoxButtons.OK, MessageBoxIcon.Error);
            }
            return 1;
        }
        return code;
    }

    private static int Install(string dir)
    {
        string staging = dir + ".new";
        string old = dir + ".old";
        RecoverPrevious(dir);   // прошлая замена оборвалась: возвращаем прежнюю копию на место, чтобы приложение не пропало
        DeleteFolder(staging);  // остаток прошлой попытки
        Extract(staging);       // старая копия пока работает: её файлы не трогаем
        string output;
        int check = RunCapture("powershell.exe", ScriptArguments(staging, "-WhatIf"), staging, out output);
        if (check != 0)
        {
            // Отказ (Install.ps1 -WhatIf не прошёл) — до остановки старой копии: она продолжает работать.
            DeleteFolder(staging);
            throw new Refused(output.Length > 0 ? output : Pick("Проверка установки не прошла.", "Перевірка встановлення не пройшла.", "The installation check failed."));
        }
        DeleteFolder(old);  // остаток прошлой замены: папка на месте, значит прежняя копия уже не нужна; если не удалось, установка прерывается до остановки старой копии
        // Мьютекс приложения держим, пока закрываем старую копию и меняем папку: запуск из Планировщика в это время выходит сам,
        // потому что приложение при старте проверяет тот же мьютекс. Задачу не выключаем, поэтому оборванная установка её не оставит выключенной.
        using (new Mutex(false, AppMutexName))
        {
            StopProcessesFrom(dir);
            ReplaceFolder(staging, dir);
        }
        try { DeleteFolder(old); } catch (Exception) { }  // прежняя копия больше не нужна; если её файлы заняты (например, антивирусом), она остаётся в .old: следующая установка снова пробует её удалить на шаге выше и без этого не начнётся
        WriteUninstallEntry(dir);
        return RunAndWait(Path.Combine(dir, "Install.exe"), "-Installer", dir);
    }

    private static string ScriptArguments(string folder, string extra)
    {
        return "-NoProfile -ExecutionPolicy Bypass -File \"" + Path.Combine(folder, "setup", "Install.ps1") + "\" " + extra;
    }

    // Прошлая замена оборвалась (например, выключили компьютер): прежняя копия лежит в .old, а папки нет. Возвращаем её.
    private static void RecoverPrevious(string dir)
    {
        string old = dir + ".old";
        if (!Directory.Exists(dir) && Directory.Exists(old)) MoveFolder(old, dir);
    }

    private static void StopProcessesFrom(string dir)
    {
        string prefix = Path.GetFullPath(dir).TrimEnd('\\') + "\\";
        int self = Process.GetCurrentProcess().Id;
        foreach (Process process in Process.GetProcesses())
        {
            try
            {
                if (process.Id == self) continue;
                string path = process.MainModule.FileName;  // у чужих процессов путь не читается: пропускаем
                if (path.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
                {
                    process.Kill();
                    process.WaitForExit(10000);
                }
            }
            catch (Exception)
            {
                // процесс уже закрыт или не наш
            }
            finally
            {
                process.Dispose();
            }
        }
    }

    // Прежнюю папку переименовываем, а не удаляем: если новую поставить не удалось, возвращаем её на место.
    private static void ReplaceFolder(string staging, string dir)
    {
        string old = dir + ".old";
        Directory.CreateDirectory(Path.GetDirectoryName(dir));
        bool hadOld = Directory.Exists(dir);
        if (hadOld) MoveFolder(dir, old);  // если не вышло, папка цела и откатывать нечего
        try
        {
            MoveFolder(staging, dir);
        }
        catch (Exception error)
        {
            if (!hadOld) throw;
            try
            {
                MoveFolder(old, dir);
            }
            catch (Exception)
            {
                throw new Exception(error.Message + "\n" + Pick(
                    "Прежняя версия осталась в папке " + old + ". Если папки " + dir + " нет, переименуй эту папку в " + dir + ".",
                    "Попередня версія лишилася в папці " + old + ". Якщо папки " + dir + " немає, перейменуй її на " + dir + ".",
                    "The previous version is still in " + old + ". If " + dir + " does not exist, rename that folder to " + dir + "."), error);
            }
            throw new Exception(error.Message + "\n" + Pick(
                "Прежняя версия восстановлена.",
                "Попередню версію відновлено.",
                "The previous version was restored."), error);
        }
    }

    // Антивирус или Проводник могут на секунду держать файлы: повторяем каждое переименование отдельно.
    private static void MoveFolder(string from, string to)
    {
        for (int attempt = 1; ; attempt++)
        {
            try
            {
                Directory.Move(from, to);
                return;
            }
            catch (IOException)
            {
                if (attempt >= 15) throw;
            }
            catch (UnauthorizedAccessException)
            {
                if (attempt >= 15) throw;
            }
            Thread.Sleep(1000);
        }
    }

    private static void DeleteFolder(string path)
    {
        if (Directory.Exists(path)) Directory.Delete(path, true);
    }

    private static bool HasFiles(string path)
    {
        return Directory.Exists(path) && Directory.GetFileSystemEntries(path).Length > 0;
    }

    // Распаковка файл за файлом: только записи папки antipererabotka, путь проверяется, чтобы не выйти за папку установки.
    // Папку не очищает: вызывается только для пустой или новой папки (ExtractOnly и Install).
    private static void Extract(string dir)
    {
        string root = Path.GetFullPath(dir).TrimEnd('\\') + "\\";
        Directory.CreateDirectory(root);
        using (Stream stream = Assembly.GetExecutingAssembly().GetManifestResourceStream(Payload))
        using (ZipArchive zip = new ZipArchive(stream, ZipArchiveMode.Read))
        {
            foreach (ZipArchiveEntry entry in zip.Entries)
            {
                string name = entry.FullName.Replace('/', '\\');
                if (name.EndsWith("\\", StringComparison.Ordinal) || !name.StartsWith(ZipFolder + "\\", StringComparison.OrdinalIgnoreCase))
                {
                    continue;  // папки в архиве только по пути файлов; всё вне папки antipererabotka нам не нужно
                }
                string target = Path.GetFullPath(Path.Combine(root, name.Substring(ZipFolder.Length + 1)));
                if (!target.StartsWith(root, StringComparison.OrdinalIgnoreCase))
                {
                    throw new InvalidDataException("путь выходит за папку установки: " + name);
                }
                Directory.CreateDirectory(Path.GetDirectoryName(target));
                entry.ExtractToFile(target, true);
            }
        }
    }

    // Запись в «Параметры → Приложения»: только для текущего пользователя, без прав администратора.
    private static void WriteUninstallEntry(string dir)
    {
        using (RegistryKey key = Registry.CurrentUser.CreateSubKey(UninstallKey))
        {
            key.SetValue("DisplayName", Title);
            key.SetValue("DisplayIcon", Path.Combine(dir, "Install.exe") + ",0");
            key.SetValue("InstallLocation", dir);
            key.SetValue("UninstallString", "\"" + Path.Combine(dir, "Uninstall.exe") + "\" -Installer");
            key.SetValue("NoModify", 1, RegistryValueKind.DWord);
            key.SetValue("NoRepair", 1, RegistryValueKind.DWord);
        }
    }

    private static int RunAndWait(string file, string arguments, string workingDir)
    {
        ProcessStartInfo info = new ProcessStartInfo(file, arguments);
        info.WorkingDirectory = workingDir;  // import app.runtime в Install.ps1 зависит от текущей папки
        info.UseShellExecute = false;
        info.CreateNoWindow = true;
        using (Process process = Process.Start(info))
        {
            process.WaitForExit();
            return process.ExitCode;
        }
    }

    // Текст из PowerShell читаем как UTF-8: Common.ps1 задаёт кодировку вывода.
    private static int RunCapture(string file, string arguments, string workingDir, out string text)
    {
        ProcessStartInfo info = new ProcessStartInfo(file, arguments);
        info.WorkingDirectory = workingDir;
        info.UseShellExecute = false;
        info.CreateNoWindow = true;
        info.RedirectStandardOutput = true;
        info.RedirectStandardError = true;
        info.StandardOutputEncoding = Encoding.UTF8;
        info.StandardErrorEncoding = Encoding.UTF8;
        StringBuilder errors = new StringBuilder();
        using (Process process = Process.Start(info))
        {
            process.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs e)
            {
                if (e.Data != null) errors.AppendLine(e.Data);
            };
            process.BeginErrorReadLine();
            string output = process.StandardOutput.ReadToEnd();
            process.WaitForExit();  // без параметров: дождаться и обработки вывода ошибок
            text = output.Trim();
            if (text.Length == 0) text = errors.ToString().Trim();
            return process.ExitCode;
        }
    }
}
