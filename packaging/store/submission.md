# Публикация в Microsoft Store: шаги, проверки и открытые решения

Что есть в этой папке: черновик листинга (`listing.md`), черновик политики (`privacy-policy.md`) и эта инструкция. Заявка с пакетом 1.0.1.0 отправлена 13.12.2026 и не прошла сертификацию: отклонено право `unvirtualizedResources` (политика 10.6.3). Пакет 1.0.2.0 собран без этого права. 13.12.2026 он заменил 1.0.1.0 в заявке, и заявка отправлена на сертификацию повторно. Пакет 1.0.2.0 прошёл сертификацию и опубликован (проверено в Partner Center 23.12.2026: «В Microsoft Store», заявка 1, пакет 1.0.2.0, дата последнего изменения 15.12.2026). Обновление 1.0.3.0 (заявка 2) отправлено на сертификацию 24.12.2026 и прошло её в тот же день, публикация запущена 24.12.2026. Пакет 1.0.0.0 перед отправкой удалён из заявки. Аккаунт и оплата не затрагивались.

## 1. Что делаешь сам

1. Создать аккаунт разработчика в Partner Center и оплатить регистрацию. Тип аккаунта и сумму смотри в Partner Center.
2. Названия зарезервированы (Reserve app name): «Антипереработка» используется, «Anti-Overwork» и «Антипереробка» закреплены за приложением 24.12.2026. По тексту Partner Center резерв снимут, если не отправить продукт в Store за три месяца (примерно до 24.03.2027). Форма допускает разные названия по языкам (24.12.2026), какое где выбрано, записано в `listing.md`. Поле `DisplayName` в манифесте сейчас «Антипереработка». Проверь, требует ли Partner Center совпадения с зарезервированным именем: поиск этого не подтвердил.
3. В разделе «Идентификация продукта» взять три значения: Identity Name, Publisher (в виде `CN=...`) и отображаемое имя издателя. Пересобрать пакет с ними. Четвёртая часть версии должна быть 0. Внимание: команда ниже перезапишет `build\msix\layout` (она зарегистрирована для тестов) и файл `dist` с той же версией. Пакеты 1.0.1.0 и 1.0.2.0 собраны отдельно, в `build\msix-1.0.1.0` и `build\msix-1.0.2.0`, поэтому эту команду для них не запускать:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\packaging\build_msix.ps1 -Version <версия> -IdentityName "<Identity Name>" -Publisher "<CN=...>" -PublisherDisplayName "<имя издателя>"
```

4. В заявке заменить пакет 1.0.1.0 на `dist\antipererabotka_1.0.2.0_x64.msix`: старый пакет удалить, в нём есть `unvirtualizedResources`. Неподписанный подойдёт: Store подписывает пакет сам. Сделано 13.12.2026.
5. Вставить тексты из `listing.md`, загрузить скриншоты (пометки там же).
6. Опубликовать политику на публичной странице (GitHub Pages, сайт или другой вариант) и вставить ссылку. Текст есть на русском и английском. Для украинского листинга переведи политику, если хочешь показывать её украинским пользователям.
7. Пройти анкету возрастного рейтинга IARC. Ответы по камере и данным — из `listing.md`.
8. Вставить заметки для сертификации (раздел 4) в поле для тестировщиков. Сделано 13.12.2026 без строки с контактом (см. раздел 2), обновлено 24.12.2026 для 1.0.3.0. Поле вмещает 6000 символов, полный текст не помещается (см. раздел 4).
9. Прогнать App Certification Kit (WACK) на текущем пакете. Выполнено 24.12.2026 на пакете 1.0.3.0 из `6b48aee`: `OVERALL_RESULT=PASS`, подробности в `RELEASE_CHECKLIST.md`. После новой сборки прогнать снова. Раньше три прогона в VM в ночь с 12 на 13 декабря 2026 (все на сборке до удаления Cli) дали `OVERALL_RESULT=FAIL`, все 24 теста FAIL. Трассировка двух последних прогонов показывает ошибку среды: в VM нет Windows SDK (`SDK References path not found` у каждого теста), TAEF не создаёт лог. Вердикта по пакету нет. Нужны Windows SDK 10.0.26100 и латинский путь к Local AppData: 24.12.2026 с обоими условиями вердикт получен.
10. Отправить на сертификацию. Сделано: заявка с пакетом 1.0.1.0 отправлена 13.12.2026, сертификация не пройдена. Заявка с пакетом 1.0.2.0 отправлена повторно 13.12.2026; сертификация пройдена, пакет опубликован (проверено 23.12.2026). Следующую версию подавать как обновление, кнопкой «Начать обновление»; решение о публикации твоё. Обновление 1.0.3.0 отправлено 24.12.2026, сертификация пройдена, кнопка «Опубликовать сейчас» нажата 24.12.2026. В параметрах отправки было выбрано «Не публиковать, пока не будет нажата кнопка „Опубликовать сейчас“».

## 2. Что проверено и что нет

Проверено на этой машине:
- Сборка папки пакета и MSIX прошла без ошибок (повторно после смены MinVersion). В манифесте пакета `MinVersion="10.0.19045.0"`, пакет 82 МБ, без подписи.
- Тесты проекта: `pytest`, 316 passed на сборке 1.0.2.0 (303 прежних, 11 в `tests/test_first_setup.py` и 2 в `tests/test_config.py`). На 18.12.2026 полный набор на рабочей копии: 515 passed; на 22.12.2026 на рабочей копии версии 1.0.3.0: 652 passed (см. `RELEASE_CHECKLIST.md`). Импорт `app.__main__` проходит. Временная папка вне репозитория.
- Манифест: Identity, Publisher, PublisherDisplayName, Version, TargetDeviceFamily, языки ru-RU, uk-UA, en-US, объявленные возможности (раздел 5).
- Регистрация пакета в режиме разработчика и запуск через псевдоним `antipererabotka`: процесс стартует, `error.log` в тестовом профиле не появился.
- В манифесте 1.0.2.0 нет `unvirtualizedResources` и `desktop6:FileSystemWriteVirtualization` (проверено по файлу пакета).
- В `app/` нет сетевых библиотек и вызовов сети: приложение не выходит в интернет.

Не проверено (вручную, на твоём экране):
- Окно настроек и переключение языка в собранном пакете.
- Экран перерыва, ночная блокировка и выход из неё в собранном пакете. В тестовом профиле блокировка идёт с 4-й по 6-ю минуту, в обычном с 02:00 до 08:00. На реальном экране без тебя я не запускал.
- Запрос доступа к камере и появление приложения в Параметрах Windows → Конфиденциальность → Камера.
- Автозапуск (StartupTask) после установки пакета.
- Удаление пакета: по справке Microsoft закрытые файлы Store-версии удаляются вместе с пакетом. Что будет с правками в обычной папке `%LOCALAPPDATA%\antipererabotka`, справка не описывает. На практике не проверено.
- Store-версия на машине, где уже стоит обычная: новые файлы идут в закрытую папку пакета, существующие файлы `%LOCALAPPDATA%\antipererabotka` Store-версия меняет на месте (справка Microsoft). Значит, данные частично общие. На машине не проверено.
- Одновременный запуск двух версий: в коде обе используют мьютекс `Local\antipererabotka-main`, второй экземпляр должен не запуститься. Справка Microsoft мьютексы не описывает. На машине не проверено.
- WACK: три прогона в VM в ночь с 12 на 13 декабря 2026 (все на сборке до удаления Cli, коммит `2a6bcb3`) дали `OVERALL_RESULT=FAIL`, 24 из 24 тестов FAIL. Трассировка двух последних прогонов показывает, что VM непригодна для WACK (нет Windows SDK). Прогон 24.12.2026 на пакете 1.0.3.0 из `6b48aee`: `PASS`.
- Пакет 1.0.2.0 прошёл сертификацию и опубликован (проверено в Partner Center 23.12.2026: «В Microsoft Store», заявка 1, пакет 1.0.2.0, дата последнего изменения 15.12.2026). Установка из Store не проверялась. Заметки для сертификации (раздел 4) вставлены в Partner Center без строки «Contact for questions»: адрес для контакта не подтверждён. 13.12.2026 отчёт отклонил `unvirtualizedResources`, в 1.0.2.0 этого права нет.
- Скриншоты в `screenshots` пересняты 23.12.2026 (5 экранов на трёх языках), что на них, написано в `listing.md`.
- Пакет заявки 2, отправленной 24.12.2026: `dist\antipererabotka_1.0.3.0_x64_2026-12-23_6b48aee.msix`, что проверено, записано в `RELEASE_CHECKLIST.md`.

## 3. Открытые решения

Эти вопросы не мешают сборке, но влияют на сертификацию и поведение. Решение за тобой.

1. **Автозапуск.** В манифесте `desktop:StartupTask` с `Enabled="true"`: приложение стартует при входе в Windows и включено по умолчанию. Правило Store на этот счёт поиском не подтверждено. Если выключить по умолчанию, после перезагрузки перерывы не работают, пока пользователь не включит автозапуск вручную.
2. **unvirtualizedResources.** Решено убрать: 13.12.2026 Store отклонил это право. Без него новые файлы Store-версии пишутся в закрытую папку пакета, а существующие файлы `%LOCALAPPDATA%\antipererabotka` она меняет на месте. Для нового пользователя Store-версии это отдельные данные. Там, где уже стоит обычная версия, данные частично общие (раздел 2).
3. **Выхода из приложения нет.** В трее нет пункта «Выход». Ночью блокировку можно снять только на 30 минут ключом или кодом. Сертификатор может спросить, как выйти. Вариант: добавить выход вне ночи.
4. **Сон через 10 минут после ночной блокировки.** Заметное поведение, в листинге оно описано прямо. Сохранять ли его, решай ты. С 23.12.2026 вместо сна можно выбрать гибернацию, выключение или «Не выключать». Вживую эти три действия не проверены.
5. **Веб-камера включена по умолчанию** (`break_presence = True`). Если сделать выключенной, упростятся анкета и политика, но функция по умолчанию будет менее заметной.
6. **Журнал растёт без очистки.** Автоудаления нет. Лимит — доработка кода, в этой задаче не делалась.
7. **Минимальная версия.** Windows 10 версии 22H2 (MinVersion 10.0.19045.0). На более старых сборках пакет не установится. Основные проверки шли на Windows 11 (сборка 10.0.26300). На Windows 10 22H2 24.12.2026 проверены установка, запуск и обновление с 1.0.2.0 до 1.0.3.0, новые функции там не проверялись.
8. **WACK: прежние находки.** На пакете 1.0.3.0 из `6b48aee` (24.12.2026) обязательные тесты пройдены, включая DPIAwarenessValidation; остались два необязательных FAIL: ArchiveFilesUsage и DetectBlockedExes. Дальше запись, сделанная до этого прогона. Обязательный тест DPIAwarenessValidation. Манифест лаунчера `antipererabotka.exe` (`packaging/build_layout.py`, строки от 36 до 52) объявляет `dpiAware` = `true/pm` и `dpiAwareness` = `PerMonitorV2, PerMonitor`. Код при старте (`app/__main__.py`, строка 79) вызывает `set_dpi_aware` из `app/winapi.py` (строка 131): `SetProcessDpiAwareness(2)`, то есть per-monitor; при `OSError` или `AttributeError` вызывается `SetProcessDPIAware()`. Окна создаёт `pythonw.exe`, его манифест не менялся. В `dist\antipererabotka_1.0.1.0_x64.msix` манифест лаунчера есть (проверено по файлу), в пакете 1.0.0.0 его нет. Вердикта WACK по текущей сборке нет: прогоны в VM в ночь с 12 на 13 декабря не дали результата (в VM нет Windows SDK), на 1.0.1.0 WACK не прогонялся. Если WACK проверит и манифест `python\pythonw.exe`, пункт не закрыт. Необязательные по отчёту: ApplicationCount (устранён удалением Cli, в текущем пакете один `Application`), ArchiveFilesUsage (три `.pkl.gz` из тестов numpy в `python/Lib/site-packages/numpy/random/tests/data/`, при распаковке PE-сигнатур не найдено, причина срабатывания не ясна) и DetectBlockedExes (`app/winapi.py:346` запускает `powershell` для паузы медиа). Что Store делает с этими тестами, по источникам не установлено.

## 4. Заметки для сертификации (English, вставить в поле Partner Center)

Поле вмещает 6000 символов, а текст ниже без строки с контактом занимает 6117. 24.12.2026 в форму вставлена сокращённая версия, 5906 символов: без предложения «For example, a save at 15:00 means…» и без абзаца «One-click USB unlock».

```text
Anti-Overwork is a Windows desktop application (Win32, packaged with the Desktop Bridge). It reminds the user to take a water break after every 30 minutes of active work and locks the screen during the night.

Read this first: on the first launch the app opens its settings window and does nothing (no breaks, no lock, no sleep) until the user presses Save. The default values can be saved as they are. After Save, breaks start at once. The night part depends on the "apply right away" option in Settings. If it is on and the local time is between 01:45 and 08:00 when the settings are saved, the bedtime report and the night lock appear immediately, and the computer goes to sleep 10 minutes later. If it is off (the default), the night up to the next 08:00 is not locked at all (no report, no lock, no sleep), and the first lock comes on the first night after that. For example, a save at 15:00 means no lock on the coming night; the first lock comes the night after. The normal profile uses a bedtime of 02:00 to 08:00 on the device's local clock. The test profile below shows the lock within minutes.

How to test quickly (test profile)
1. Install the package. Open PowerShell and run: antipererabotka --test
   Timings are counted from the app start: a break after 2 minutes of active work (its buttons become available after 15 seconds away from the camera); the bedtime report at minute 3; the night lock from minute 4 to minute 6, on all monitors. The emergency code waits 20 seconds and unlocks for 30 seconds. The computer does not sleep in the test profile.
2. In the test profile, Ctrl+Shift+F12 lifts the current lock for 30 seconds. A night lock returns until its end at minute 6. Test data is written under %LOCALAPPDATA%\antipererabotka\test (for a packaged app this is the package's private storage).

Normal profile (Start menu): a break every 30 minutes of active work, lasting 5 minutes away from the screen (with the webcam check on, the timer stops while a face is seen). Bedtime is 02:00 by default, the report appears at 01:45, and the lock lasts until 08:00. Bedtime can be changed in the Settings window; the report and reminder move with it. Changes to the schedule and limits apply at the next morning time (08:00 by default), unless the user chooses to apply them right away in Settings.

Break screen: a full-screen window on all monitors. With the optional webcam check on, the timer stops while a face is seen in the camera image and runs only while it is not; without the check the timer simply runs. When the timer reaches zero, the buttons "I drank water" and "Snooze for 10 min" become available. Snooze is allowed once per break. The check can be turned off in Settings.

Input during breaks and the night lock: a low-level keyboard hook blocks the Windows key, Alt+Tab, Alt+F4, Alt+Esc, Ctrl+Esc and Ctrl+Shift+Esc. Ctrl+Alt+Del and the Windows security screen are not intercepted.

Night lock: from bedtime until 08:00, on all monitors. It can be lifted only for a limited time. A USB key (created in Settings and written to a removable drive) unlocks the screen for 30 minutes, up to 7 times per night. An emergency code shown on the lock screen unlocks it for 30 minutes after a waiting period that starts when the code is entered (1 minute by default; the user can set 0 to 60 minutes in Settings; 0 means the code works at once), up to 3 times per night. Afterwards the lock returns until 08:00. By default the computer goes to sleep 10 minutes after the night lock appears, unless the user ticked "AI is working in the background" in the bedtime report and AI tools are running; in that case sleep follows once they have been idle for 10 minutes.

Night action: in Settings, on the Night tab, the user can replace sleep with Hibernate, Shut down or Stay on. Each of these requires ticking a consent box under a description of the consequences. The action can be cancelled for the night on the lock screen. Hibernate and Shut down run at most once per night, only after 60 seconds without input and only when the microphone is free. Programs are never closed by force. While Windows is closing programs, the lock is lifted for up to 2 minutes so that the user can answer prompts about unsaved work.

Programs that must not be disturbed: on the Programs tab the user can list up to 5 programs. While a listed program uses the microphone, plays sound for at least 5 seconds or is the front window with recent input, breaks and the night lock wait. The list is empty by default.

One-click USB unlock: the Settings option "The USB key unlocks with one button, no code" is off by default.

Restricted capabilities:
- runFullTrust: the app is a Python (tkinter) desktop application with an embedded runtime. Full trust is needed for its windows, the tray icon, the low-level keyboard hook, and the system sleep, hibernate or shutdown call used after the night lock.
- webcam (device capability): an optional face-presence check, used only on the break screen. Frames are processed in memory and are never stored or sent.

The app is called "Антипереработка" in Russian, "Антипереробка" in Ukrainian and "Anti-Overwork" in English.

Privacy: no network access, no accounts, no in-app purchases, no advertising, no analytics. Data stays on the device: settings, an event journal and an error log. The app does not record audio or video. It reads the Windows microphone and webcam access log and the list of programs that are recording or playing sound, to detect calls and listed programs in use. File names of listed programs are written to the local journal.

Startup: the app registers a Windows startup task. The user can disable it in Settings > Apps > Startup.

Closing the app: the tray menu has no Exit item; its items are "Today’s stats" and "Settings". To close a running copy, end the antipererabotka.exe process in Task Manager, and end pythonw.exe too if it is still running, because the windows run in pythonw.exe. Do this when no break or night lock is on screen: the hook blocks Ctrl+Shift+Esc during them (it blocks any Ctrl+Esc), and the lock windows are topmost.

Contact for questions: [email].
```

## 5. Объявленные возможности манифеста

| Элемент | Зачем | Что проверить или решить |
|---|---|---|
| `runFullTrust` (rescap) | Настольное приложение на Python (tkinter), упакованное через Desktop Bridge | Ограниченная возможность: обоснование есть в заметках |
| `DeviceCapability webcam` | Проверка присутствия на экране перерыва, по умолчанию включена, выключается в настройках | Вручную проверить, что камера работает в пакете и появляется в Параметрах |
| `desktop:StartupTask` с `Enabled="true"` | Запуск при входе в Windows | Раздел 3, пункт 1 |
| `uap5:AppExecutionAlias` `antipererabotka.exe` | Команда из PowerShell (`antipererabotka --test`), задача Планировщика при установке через `install.ps1 -Msix` | Для Store-версии нужна только для тестирования |
