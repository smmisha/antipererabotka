# Политика конфиденциальности «Антипереработки»

Черновик для публикации. Перед публикацией проверь каждый пункт на своём компьютере и заполни квадратные скобки.

Версия приложения: 1.0.0.0. Дата: [дата публикации]. Разработчик: socialmediamisha. Контакт: [почта или страница поддержки].

## Коротко

Антипереработка работает только на твоём компьютере. Она не подключается к интернету, не передаёт данные разработчику или третьим лицам и не требует учётной записи.

## Какие данные хранятся и где

Все файлы лежат в папке `%LOCALAPPDATA%\antipererabotka`. Тестовый профиль пишет в подпапку `test`.

| Файл | Что внутри | Для чего |
|---|---|---|
| config.json | Настройки, язык, твои правки текстов и SHA-256-хэш USB-ключа. Сам ключ в этом файле не хранится | Работа приложения |
| antipererabotka.sqlite3 | Журнал событий: время и тип события (перерыв показан, вода выпита, перерыв отложен, блокировка, разблокировка, сон, пауза медиа, перерыв отложен из-за звонка, запуск, изменение настроек, режим «ИИ»). Итоги активного времени и состояние приложения | Статистика и отчёт за день |
| error.log | Тексты ошибок и трассировки. Могут содержать пути к файлам на твоём компьютере | Диагностика |

В журнале нет нажатий клавиш, содержимого экрана, названий окон, имён файлов и содержимого медиа.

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

## Звонки

Чтобы не показывать перерыв во время звонка, приложение читает из реестра Windows журнал доступа к микрофону и веб-камере: какие программы их сейчас используют. Названия программ и история доступа не сохраняются. В журнал попадает только факт, что перерыв отложен из-за звонка. Звук и видео звонка приложение не записывает. Во время перерыва, пока работает проверка присутствия по веб-камере, звонок определяется только по микрофону: звонок, в котором занята только камера, в этот момент не распознаётся.

## Клавиатура и мышь

Для определения простоя приложение использует только время последнего действия. Во время перерыва и блокировки оно видит нажатия клавиш только затем, чтобы заблокировать сочетания Win, Alt+Tab, Alt+F4, Alt+Esc и Ctrl+Esc. Нажатия не записываются и не передаются.

## Медиа

Во время перерыва и блокировки приложение ставит на паузу медиасессии Windows, которые сообщают, что воспроизводят звук или видео. Названия и содержимое не читаются и не сохраняются. В журнал попадает только количество поставленных на паузу сессий.

## Сеть и третьи стороны

- Приложение не подключается к интернету и ничего не отправляет.
- В нём нет рекламы, аналитики и сторонних сервисов.
- Microsoft Store и Windows ведут собственный учёт установок и сбоев по своим правилам. Приложение на это не влияет.

## Хранение и удаление

- Данные лежат на твоём компьютере, пока ты их не удалишь.
- Очистить журнал можно: закрой приложение и удали файл `antipererabotka.sqlite3`. Чтобы удалить всё, удали папку `%LOCALAPPDATA%\antipererabotka`.
- [Проверь перед публикацией: удаление приложения через Параметры Windows эту папку не удаляет. См. submission.md, раздел 2.]

## Твои возможности

- Выключить проверку веб-камерой и режим «ИИ работает ночью» в настройках.
- Удалить журнал или папку с данными.
- Удалить приложение через Параметры Windows.

## Изменения

Если приложение начнёт собирать другие данные или подключаться к интернету, эта политика будет обновлена до выпуска такой версии.

---

# Privacy Policy for Antipererabotka

Draft for publication. Before publishing, check each statement on your own computer and fill in the brackets.

App version: 1.0.0.0. Date: [publication date]. Developer: socialmediamisha. Contact: [email or support page].

## In short

Antipererabotka works only on your computer. It does not connect to the internet, does not send data to the developer or third parties, and does not require an account.

## What data is stored and where

All files are in `%LOCALAPPDATA%\antipererabotka`. The test profile writes to the `test` subfolder.

| File | Contents | Purpose |
|---|---|---|
| config.json | Settings, language, your text edits and the SHA-256 hash of the USB key. The key itself is not stored in this file | Operation of the app |
| antipererabotka.sqlite3 | Event journal: time and type of events (break shown, water drunk, break snoozed, lock, unlock, sleep, media paused, break postponed because of a call, start, settings change, AI mode). Totals of active time and the app state | Statistics and the daily report |
| error.log | Error messages and tracebacks; may contain file paths on your computer | Diagnostics |

The journal contains no keystrokes, screen content, window titles, file names or media content.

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

## Calls

To avoid showing a break during a call, the app reads the Windows access log for the microphone and the webcam from the registry: which programs are using them right now. Program names and access history are not stored. The journal records only the fact that a break was postponed because of a call. The app does not record call audio or video. During a break, while the webcam presence check is running, a call is detected only by the microphone: a call that uses only the camera is not recognized at that moment.

## Keyboard and mouse

The app only knows the time of the last input, to detect idle time. Keystrokes are not recorded. During breaks and locks it blocks the Windows key, Alt+Tab, Alt+F4, Alt+Esc and Ctrl+Esc; it does not read or store other input.

## Media

During breaks and locks the app pauses Windows media sessions that report playing audio or video. Titles and content are not read or stored. The journal records only the number of sessions paused.

## Network and third parties

- The app does not connect to the internet and does not send anything.
- It contains no advertising, analytics or third-party services.
- Microsoft Store and Windows keep their own installation and crash statistics under their own policies; the app does not affect them.

## Storage and deletion

- Data stays on your computer until you delete it.
- To clear the journal, close the app and delete `antipererabotka.sqlite3`. To remove everything, delete the folder `%LOCALAPPDATA%\antipererabotka`.
- [Check before publishing: removing the app through Windows Settings does not delete this folder. See submission.md, section 2.]

## Your choices

- Turn off the webcam check and the "AI works at night" mode in Settings.
- Delete the journal or the data folder.
- Uninstall the app from Windows Settings.

## Changes

If the app starts collecting other data or connecting to the internet, this policy will be updated before that version is released.
