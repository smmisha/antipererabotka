# Политика конфиденциальности «Антипереработки»

Черновик для публикации. Перед публикацией проверь каждый пункт на своём компьютере и заполни квадратные скобки.

Версия приложения: 1.0.3.0. Дата: [дата публикации]. Разработчик: [имя издателя из Partner Center]. Контакт: [почта или страница поддержки].

## Коротко

Антипереработка работает только на твоём компьютере. Она не подключается к интернету, не передаёт данные разработчику или третьим лицам и не требует учётной записи.

## Какие данные хранятся и где

В версии из Microsoft Store файлы лежат в закрытой папке пакета внутри `%LOCALAPPDATA%\Packages`, её создаёт Windows. В версии не из Store все файлы лежат в папке `%LOCALAPPDATA%\antipererabotka`. Тестовый профиль пишет в подпапку `test`.

[Проверь перед публикацией: если на компьютере уже стоит версия не из Store, Store-версия меняет существующие файлы в `%LOCALAPPDATA%\antipererabotka` на месте. На машине не проверено, см. submission.md, раздел 2.]

| Файл | Что внутри | Для чего |
|---|---|---|
| config.json | Настройки, язык, твои правки текстов, имена файлов программ из списка «Программы, которым нельзя мешать» (например, Zoom.exe), отметка, что ты согласился с последствиями ночного действия, и SHA-256-хэш USB-ключа. Сам ключ в этом файле не хранится. Если файл был повреждён и ты подтвердил замену, прежний файл сохраняется рядом как `config.json.bak` | Работа приложения |
| antipererabotka.sqlite3 | Журнал событий: время и тип события (перерыв показан, вода выпита, перерыв отложен, блокировка, разблокировка, сон, пауза медиа, перерыв отложен из-за звонка или программы из твоего списка, ночная блокировка задержана такой программой, ночное действие запущено, выполнено, не удалось или отменено, запуск, изменение настроек, режим «ИИ», перевод часов, обход блокировки, смена часового пояса, сбой с выключением блокировки, ошибка в файле настроек, USB-ключ записан на флешку, принят аварийный код, первая настройка с ночью до утра без блокировки, настройки отложены до утра или отложенная правка отменена, пауза медиа пропущена из-за звонка). При изменении настроек записываются и их значения. Для программ из твоего списка записывается имя файла и причина: микрофон, звук или окно впереди. Итоги активного времени и состояние приложения | Статистика и отчёт за день |
| error.log | Тексты ошибок и трассировки. Могут содержать пути к файлам на твоём компьютере | Диагностика |

В журнале нет нажатий клавиш, содержимого экрана, заголовков окон, имён твоих документов и содержимого медиа. Имена программ попадают в него в двух случаях: программы из твоего списка и программы ИИ (см. ниже).

Журнал не очищается автоматически: он растёт, пока ты его не удалишь.

## USB-ключ

Ключ для снятия ночной блокировки создаётся в настройках и записывается на флешку в файл `antipererabotka.key`. На компьютере хранится только хэш ключа. Тот, у кого есть флешка, может снять ночную блокировку, поэтому храни её отдельно.

## Веб-камера

- Камера используется только на экране перерыва и только если включён параметр «Пока ты у экрана, таймер перерыва стоит (веб-камера)». Он включён по умолчанию. Выключить его можно в настройках.
- Кадры обрабатываются в памяти: приложение ищет на них лицо. Изображение и видео не записываются на диск и никуда не передаются.
- Если камеры нет или её занимает другая программа, приложение работает по таймеру без проверки присутствия.

## Программы ИИ ночью

- Если в настройках включён режим «ИИ работает ночью» (включён по умолчанию), с 01:45 до 08:00 приложение раз в 15 секунд смотрит, запущены ли программы из списка ИИ-инструментов, и сколько процессора и дисковых операций они используют. Список по умолчанию: claude.exe, Code.exe, codex.exe, Antigravity.exe. Программы node.exe и python.exe учитываются, только если в командной строке есть ИИ.
- Эти измерения не сохраняются. Имена программ попадают в журнал только тогда, когда ты отмечаешь «Сейчас в фоне работает ИИ» в отчёте перед сном и когда этот режим начинается.

## Звонки и звук

Чтобы не показывать перерыв во время звонка, приложение читает из реестра Windows журнал доступа к микрофону и веб-камере: какие программы их сейчас используют. Кроме того, раз в секунду оно спрашивает у Windows, какие программы сейчас записывают или воспроизводят звук. Сам звук оно не слышит и не записывает. Имя программы, которая ведёт звонок, может появиться в подсказке у значка в трее, но не сохраняется. В журнал попадает только факт, что перерыв отложен из-за звонка. Исключение — программы из твоего списка, о них в следующем разделе. Видео звонка приложение не записывает. Во время перерыва, пока работает проверка присутствия по веб-камере, звонок определяется только по микрофону: звонок, в котором занята только камера, в этот момент не распознаётся.

## Программы, которым нельзя мешать

- Список пуст, пока ты сам не добавишь в него программу. Пока в нём что-то есть, приложение определяет, какая программа сейчас впереди. Читается только имя её файла, заголовок и содержимое окна не читаются.
- Когда программа из списка откладывает перерыв или ночную блокировку, её имя записывается в журнал. Для ночной блокировки записывается и причина: микрофон, звук или окно впереди. Имена программ не из списка так не сохраняются.
- Когда ты открываешь выбор программ, приложение смотрит, у каких программ сейчас есть окно, и показывает их. Чтобы найти программу и её значок, оно читает список запущенных процессов и записи Windows об установленных и ранее запускавшихся программах. Эти сведения и пути к файлам не сохраняются. Значки читаются из файлов программ на твоём компьютере.

## Клавиатура и мышь

Для определения простоя приложение использует только время последнего действия с клавиатуры или мыши. Какие клавиши нажаты, приложение не записывает. Во время перерыва и блокировки оно включает перехват клавиатуры: получает каждое нажатие, но блокирует только сочетания Win, Alt+Tab, Alt+F4, Alt+Esc, Ctrl+Esc и Ctrl+Shift+Esc, остальные нажатия пропускает. Нажатия нигде не сохраняются и не передаются.

## Медиа

Во время перерыва и блокировки приложение ставит на паузу медиасессии Windows, которые сообщают, что воспроизводят звук или видео. Названия и содержимое не читаются и не сохраняются. В журнал попадает только количество поставленных на паузу сессий.

## Сеть и третьи стороны

- Приложение не подключается к интернету и ничего не отправляет.
- В нём нет рекламы, аналитики и сторонних сервисов.
- Microsoft Store и Windows ведут собственный учёт установок и сбоев по своим правилам. Приложение на это не влияет.

## Хранение и удаление

- Данные лежат на твоём компьютере, пока ты их не удалишь.
- Очистить журнал можно: останови программу в Диспетчере задач (процесс `antipererabotka.exe`) и удали файл `antipererabotka.sqlite3`. Если после неё остался процесс `pythonw.exe` (окна приложения показываются из него), заверши и его в Диспетчере задач. Во время показа перерыва и ночной блокировки сочетания Ctrl+Esc и Ctrl+Shift+Esc заблокированы, поэтому Диспетчер задач этим сочетанием в эти минуты не открывается. Чтобы удалить всё, удали папку с данными (см. раздел «Какие данные хранятся и где»).
- [Проверь перед публикацией: что происходит с папкой с данными при удалении приложения через Параметры Windows, не проверено. См. submission.md, раздел 2.]

## Твои возможности

- Выключить проверку веб-камерой и режим «ИИ работает ночью» в настройках.
- Убрать программу из списка «Программы, которым нельзя мешать». Записи о ней, сделанные раньше, останутся в журнале, пока ты его не удалишь.
- Удалить журнал или папку с данными.
- Удалить приложение через Параметры Windows, раздел «Приложения».

## Изменения

Если приложение начнёт собирать другие данные или подключаться к интернету, эта политика будет обновлена до выпуска такой версии.

---

# Privacy Policy for Antipererabotka

Draft for publication. Before publishing, check each statement on your own computer and fill in the brackets.

App version: 1.0.3.0. Date: [publication date]. Developer: [publisher name from Partner Center]. Contact: [email or support page].

## In short

Antipererabotka works only on your computer. It does not connect to the internet, does not send data to the developer or third parties, and does not require an account.

## What data is stored and where

In the Microsoft Store version, files are in a closed package folder inside `%LOCALAPPDATA%\Packages`, which Windows creates. In the version not from the Store, all files are in `%LOCALAPPDATA%\antipererabotka`. The test profile writes to the `test` subfolder.

[Check before publishing: if the version not from the Store is already installed on the computer, the Store version changes the existing files in `%LOCALAPPDATA%\antipererabotka` in place. Not verified on a machine, see submission.md, section 2.]

| File | Contents | Purpose |
|---|---|---|
| config.json | Settings, language, your text edits, the file names of programs in the "Programs that must not be disturbed" list (for example, Zoom.exe), a mark that you accepted the consequences of a night action, and the SHA-256 hash of the USB key. The key itself is not stored in this file. If the file was damaged and you agreed to replace it, the old file is kept next to it as `config.json.bak` | Operation of the app |
| antipererabotka.sqlite3 | Event journal: time and type of events (break shown, water drunk, break snoozed, lock, unlock, sleep, media paused, break postponed because of a call or a program from your list, night lock held off by such a program, night action started, completed, failed or cancelled, start, settings change, AI mode, clock change, lock bypass, time zone change, failsafe (lock turned off after 10 failures in a row), settings file error, USB key written to a flash drive, emergency code accepted, first setup with night not locked until morning, settings postponed until morning or a postponed change cancelled, media pause skipped because of a call). When settings change, their values are recorded too. For programs from your list, the file name and the reason (microphone, sound or front window) are recorded. Totals of active time and the app state | Statistics and the daily report |
| error.log | Error messages and tracebacks; may contain file paths on your computer | Diagnostics |

The journal contains no keystrokes, screen content, window titles, names of your documents or media content. Program names are recorded in two cases: programs from your list and AI tools (see below).

The journal is not cleaned up automatically; it grows until you delete it.

## USB key

The key for lifting the night lock is created in Settings and written to a flash drive as the file `antipererabotka.key`. Only a hash of the key is kept on the computer. Anyone with the flash drive can lift the night lock, so keep it separate.

## Webcam

- The camera is used only on the break screen, and only if "Pause the break timer while you are at the screen (webcam)" is on. It is on by default; you can turn it off in Settings.
- Frames are processed in memory to detect a face. Images and video are not written to disk and are not sent anywhere.
- If there is no camera or another program is using it, the app works by timer alone.

## AI tools at night

- If the "AI works at night" mode is on (on by default), from 01:45 to 08:00 the app checks every 15 seconds whether programs from its AI tools list are running, and how much processor time and disk activity they use. The default list is claude.exe, Code.exe, codex.exe and Antigravity.exe. node.exe and python.exe count only if their command line mentions AI.
- These measurements are not stored. Program names go to the journal only when you tick "AI is working in the background" in the bedtime report and when that mode starts.

## Calls and sound

To avoid showing a break during a call, the app reads the Windows access log for the microphone and the webcam from the registry: which programs are using them right now. In addition, once a second it asks Windows which programs are recording or playing sound. It does not hear or record the sound itself. The name of the program in a call may appear in the tray icon tooltip but is not stored. The journal records only the fact that a break was postponed because of a call. Programs from your own list are the exception; see the next section. The app does not record call video. During a break, while the webcam presence check is running, a call is detected only by the microphone: a call that uses only the camera is not recognized at that moment.

## Programs that must not be disturbed

- The list is empty until you add a program to it. While it has entries, the app checks which program is in front. Only the name of its file is read, not the title or content of the window.
- When a listed program postpones a break or the night lock, its name is written to the journal. For the night lock the reason is written too: microphone, sound or front window. Names of programs that are not on the list are not stored this way.
- When you open the program picker, the app checks which programs have a window right now and shows them. To find a program and its icon, it reads the list of running processes and the Windows records of installed and previously started programs. This information and the file paths are not stored. Icons are read from the program files on your computer.

## Keyboard and mouse

The app only knows the time of the last keyboard or mouse input, to detect idle time. It does not record which keys are pressed. During breaks and locks it installs a keyboard hook: it receives every key press, but blocks only the Windows key, Alt+Tab, Alt+F4, Alt+Esc, Ctrl+Esc and Ctrl+Shift+Esc, and passes the other presses on. Key presses are not stored or sent anywhere.

## Media

During breaks and locks the app pauses Windows media sessions that report playing audio or video. Titles and content are not read or stored. The journal records only the number of sessions paused.

## Network and third parties

- The app does not connect to the internet and does not send anything.
- It contains no advertising, analytics or third-party services.
- Microsoft Store and Windows keep their own installation and crash statistics under their own policies; the app does not affect them.

## Storage and deletion

- Data stays on your computer until you delete it.
- To clear the journal, stop the app in Task Manager (process `antipererabotka.exe`) and delete `antipererabotka.sqlite3`. If the `pythonw.exe` process is still running after it (the app's windows are shown from it), end that process in Task Manager too. During the display of a break and the night lock, Ctrl+Esc and Ctrl+Shift+Esc are blocked, so Task Manager cannot be opened with that combination during those minutes. To remove everything, delete the data folder (see "What data is stored and where").
- [Check before publishing: whether the data folder is deleted when the app is removed through Windows Settings has not been verified. See submission.md, section 2.]

## Your choices

- Turn off the webcam check and the "AI works at night" mode in Settings.
- Remove a program from the "Programs that must not be disturbed" list. Records already made about it stay in the journal until you delete it.
- Delete the journal or the data folder.
- Uninstall the app from Windows Settings, Apps section.

## Changes

If the app starts collecting other data or connecting to the internet, this policy will be updated before that version is released.
