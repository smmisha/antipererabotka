АНТИПЕРЕРАБОТКА {{VERSION}} — портативная сборка от {{DATE}}
Windows 10 22H2 или Windows 11, 64 бита. Python и другие программы ставить не нужно.
Українською і English — нижче / below.

ЧТО ЭТО
Приложение блокирует экран, чтобы ты вставал выпить воды и вовремя ложился спать.
 - Днём: после каждых {{INTERVAL}} минут активной работы — перерыв {{BREAK_MIN}} минут.
 - Ночью: в {{REPORT}} отчёт за день, с {{NIGHT}} до {{MORNING}} экран заблокирован.
 - Ночью экран открывается только USB-ключом (флешка) или экстренным кодом с ожиданием.
   Пункта «Выход» нет: так задумано.
Расписание, язык и ключ на флешке меняются в настройках: значок в трее, «Настройки».

УСТАНОВКА (около минуты, права администратора не нужны)
 1. Распакуй архив целиком в постоянную папку: правый щелчок по архиву, «Извлечь всё…».
    Из окна архива ничего не запускай.
 2. Дважды щёлкни Install.exe.
 3. Откроется окно с результатом: нажми OK. Приложение запустится, значок появится в трее (стрелка «^» на панели задач).
    Дальше оно само стартует при входе в Windows.
Пока настройки не сохранены в окне «Настройки», приложение ничего не блокирует: ни днём, ни ночью.
Если сохранить их ночью после {{NIGHT}} с «сразу», экран заблокируется до утра сразу.
С {{REPORT}} до {{MORNING}} ключ на флешку не создаётся. Если флешки с ключом нет, останется экстренный код.
Программы в архиве не подписаны, в том числе три .exe, поэтому Windows может предупредить о неизвестном издателе:
«Подробнее», затем «Выполнить в любом случае». Предупреждений будет меньше, если до распаковки
открыть «Свойства» архива и поставить галочку «Разблокировать».
Потом не перемещай и не удаляй папку. Если переносишь, запусти Install.exe заново.

СНАЧАЛА ПОСМОТРЕТЬ
Test.exe — тестовый режим, ничего не устанавливает. Перерыв через 2 минуты, отчёт через 3,
ночная блокировка с 4-й по 6-ю минуту. Выйти из любой блокировки: Ctrl+Shift+F12 (на ноутбуке
может понадобиться Fn). Остановить тест: закрой чёрное окно.

ЕСЛИ БЛОКИРОВКА НЕ СНИМАЕТСЯ
Ctrl+Alt+Del, Диспетчер задач, вкладка «Подробности», pythonw.exe, «Снять задачу».
Чтобы приложение не вернулось через 5 минут, запусти Uninstall.exe.

УДАЛЕНИЕ
Запусти Uninstall.exe (выключит автозапуск и закроет приложение), потом удали папку.
Настройки и журнал лежат в %LOCALAPPDATA%\antipererabotka: удали их вручную, если не нужны.

ПРИВАТНОСТЬ
Всё работает только на твоём компьютере: приложение не подключается к интернету и ничего не
отправляет. Веб-камера включается только на перерыве, чтобы понять, что ты у экрана: кадры
обрабатываются в памяти и не сохраняются. Камеру можно выключить в настройках. Если камеры нет
или доступ к ней закрыт, перерыв идёт по времени, как обычно. Нажатия клавиш не записываются:
во время блокировки приложение видит их только затем, чтобы заблокировать Win, Alt+Tab, Alt+F4,
Alt+Esc, Ctrl+Esc и Ctrl+Shift+Esc.

ЕСЛИ НЕ ЗАПУСКАЕТСЯ
 - Install.exe сам проверяет, что приложение запускается, и пишет причину, если нет.
 - Windows N и KN (без медиафункций): без Media Feature Pack от Microsoft приложение
   запускается, но веб-камера может не открыться, и тогда перерыв идёт по времени.
   Работа камеры на этих редакциях на машине не проверена.
 - Если Windows полностью запрещает запуск (Smart App Control): приложение не подписано,
   на этом компьютере оно не заработает.
 - Ошибки работы пишутся в error.log в папке %LOCALAPPDATA%\antipererabotka.


================================================================================================

АНТИПЕРЕРОБКА {{VERSION}} — портативна збірка від {{DATE}}
Windows 10 22H2 або Windows 11, 64 біти. Python та інші програми встановлювати не потрібно.

ЩО ЦЕ
Застосунок блокує екран, щоб ти вставав попити води і вчасно лягав спати.
 - Вдень: після кожних {{INTERVAL}} хвилин активної роботи — перерва {{BREAK_MIN}} хвилин.
 - Вночі: о {{REPORT}} звіт за день, з {{NIGHT}} до {{MORNING}} екран заблоковано.
 - Вночі екран відкривається лише USB-ключем (флешка) або екстреним кодом з очікуванням.
   Пункту «Вихід» немає: так задумано.
Розклад, мову і ключ на флешці змінюють у налаштуваннях: значок у треї, «Налаштування».

ВСТАНОВЛЕННЯ (близько хвилини, права адміністратора не потрібні)
 1. Розпакуй архів повністю в постійну папку: права кнопка на архіві, «Видобути все…».
    З вікна архіву нічого не запускай.
 2. Двічі клацни Install.exe.
 3. Відкриється вікно з результатом: натисни OK. Застосунок запуститься, значок з'явиться в треї (стрілка «^» на панелі завдань).
    Далі він сам стартує при вході у Windows.
Доки налаштування не збережено у вікні «Налаштування», застосунок нічого не блокує: ні вдень, ні вночі.
Якщо зберегти їх вночі після {{NIGHT}} з «одразу», екран заблокується до ранку одразу.
З {{REPORT}} до {{MORNING}} ключ на флешку не створюється. Якщо флешки з ключем немає, лишається екстрений код.
Програми в архіві не підписані, зокрема три .exe, тому Windows може попередити про невідомого видавця: «Докладніше»,
потім «Все одно виконати». Попереджень буде менше, якщо до розпакування відкрити «Властивості»
архіву і поставити позначку «Розблокувати».
Потім не переміщуй і не видаляй папку. Якщо переносиш, запусти Install.exe знову.

СПОЧАТКУ ПОДИВИТИСЯ
Test.exe — тестовий режим, нічого не встановлює. Перерва через 2 хвилини, звіт через 3, нічне
блокування з 4-ї по 6-ту хвилину. Вийти з будь-якого блокування: Ctrl+Shift+F12 (на ноутбуці
може знадобитися Fn). Зупинити тест: закрий чорне вікно.

ЯКЩО БЛОКУВАННЯ НЕ ЗНІМАЄТЬСЯ
Ctrl+Alt+Del, Диспетчер завдань, вкладка «Подробиці», pythonw.exe, «Зняти завдання».
Щоб застосунок не повернувся за 5 хвилин, запусти Uninstall.exe.

ВИДАЛЕННЯ
Запусти Uninstall.exe (вимкне автозапуск і закриє застосунок), потім видали папку.
Налаштування і журнал лежать у %LOCALAPPDATA%\antipererabotka: видали їх вручну, якщо не потрібні.

ПРИВАТНІСТЬ
Усе працює лише на твоєму комп'ютері: застосунок не підключається до інтернету і нічого не
надсилає. Вебкамера вмикається лише на перерві, щоб зрозуміти, що ти біля екрана: кадри
обробляються в пам'яті й не зберігаються. Камеру можна вимкнути в налаштуваннях. Якщо камери
немає або доступ до неї закрито, перерва йде за часом, як зазвичай. Натискання клавіш не
записуються: під час блокування застосунок бачить їх лише для того, щоб заблокувати Win,
Alt+Tab, Alt+F4, Alt+Esc, Ctrl+Esc і Ctrl+Shift+Esc.

ЯКЩО НЕ ЗАПУСКАЄТЬСЯ
 - Install.exe сам перевіряє, що застосунок запускається, і пише причину, якщо ні.
 - Windows N і KN (без медіафункцій): без Media Feature Pack від Microsoft застосунок
   запускається, але вебкамера може не відкритися, і тоді перерва йде за часом.
   Роботу камери на цих редакціях на комп'ютері не перевіряли.
 - Якщо Windows повністю забороняє запуск (Smart App Control): застосунок не підписано,
   на цьому комп'ютері він не запрацює.
 - Помилки роботи пишуться в error.log у папці %LOCALAPPDATA%\antipererabotka.


================================================================================================

ANTIPERERABOTKA {{VERSION}} — portable build of {{DATE}}
Windows 10 22H2 or Windows 11, 64-bit. You do not need to install Python or anything else.

WHAT IT IS
The app locks the screen so that you get up for a glass of water and go to bed on time.
 - By day: after every {{INTERVAL}} minutes of active work, a {{BREAK_MIN}}-minute break.
 - At night: a report for the day at {{REPORT}}; the screen is locked from {{NIGHT}} to {{MORNING}}.
 - At night the screen opens only with a USB key (a flash drive) or with an emergency code
   after a wait. There is no "Exit" item, by design.
Schedule, language and the USB key are in Settings: tray icon, "Settings".

INSTALLATION (about a minute, no administrator rights needed)
 1. Extract the whole archive to a permanent folder: right-click it, "Extract All...".
    Do not run anything from inside the archive window.
 2. Double-click Install.exe.
 3. A window with the result opens: press OK. The app starts and its icon appears in the tray (the ^ arrow on the taskbar).
    From then on it starts by itself when you sign in to Windows.
Until you press Save in the Settings window, the app blocks nothing, neither by day nor at night.
If you save at night after {{NIGHT}} with "right away", the screen locks until morning at once.
From {{REPORT}} to {{MORNING}} a key cannot be made on a USB drive. If there is no USB drive with a key, only the emergency code is left.
The app and its three .exe files are not code-signed, so Windows may warn about an unknown publisher: "More info", then
"Run anyway". You get fewer warnings if you open the archive's Properties before extracting
and tick "Unblock".
Do not move or delete the folder afterwards. If you move it, run Install.exe again.

TRY IT FIRST
Test.exe is a test mode and installs nothing. A break after 2 minutes, the report after 3, the
night lock from minute 4 to 6. Leave any lock with Ctrl+Shift+F12 (on a laptop you may need Fn).
Stop the test: close the black window.

IF A LOCK WILL NOT GO AWAY
Ctrl+Alt+Del, Task Manager, the Details tab, pythonw.exe, End task.
To keep the app from coming back in 5 minutes, run Uninstall.exe.

REMOVAL
Run Uninstall.exe (turns autostart off and closes the app), then delete the folder.
Settings and the journal are in %LOCALAPPDATA%\antipererabotka; delete them by hand if you do
not need them.

PRIVACY
Everything stays on your computer: the app does not connect to the internet and sends nothing.
The webcam is used only during a break, to see that you are at the screen: frames are processed
in memory and never saved. You can turn the camera off in Settings. If there is no camera or
access to it is blocked, the break runs on the timer, as usual. Key presses are not recorded:
while the screen is locked the app sees them only to block Win, Alt+Tab, Alt+F4, Alt+Esc, Ctrl+Esc and
Ctrl+Shift+Esc.

IF IT DOES NOT START
 - Install.exe checks that the app starts and prints the reason if it does not.
 - Windows N and KN (without media features): without Microsoft's Media Feature Pack the app
   starts, but the webcam may fail to open, and then the break runs on the timer. Webcam
   operation on these editions has not been checked on a machine.
 - If Windows blocks it completely (Smart App Control): the app is not signed and will not run
   on this computer.
 - Runtime errors are written to error.log in %LOCALAPPDATA%\antipererabotka.
