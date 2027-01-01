DEFAULT_HELP_MODE_KEY = "prefire"

HELP_CONTENT = {
    "en": {
        "prefire": (
            "Join a party, choose a voting mode and a target, then press Auto vote. "
            "The app waits until it can vote for that player.\n\n"
            "• Single once (A) sends one vote and stops.\n"
            "• Single loop (B) votes for the same player each time voting opens.\n"
            "• Multiple targets (C) assigns each row to a turn. In each phase the first matching row plays. "
            "Other rows stay in the queue. The list of night actions follows your role.\n\n"
            "The stop list is shared across modes. Protection starts off for every role. "
            "Enable it separately on each mode card. An enabled mode avoids listed targets. "
            "Click Edit to manage teammates and public checks. Claims may be false. "
            "The boss’s child is on the city team and is exempt from the stop list, including manual entries.\n\n"
            "Day reactions watch new votes only. They stop after one send or at day end.\n"
            "• Anti-finish protects the selected player in the last six seconds by default. "
            "It only sends a vote that ties the score, preferring your mafia marks in Live log.\n"
            "• Auto reply can be armed before the day begins. It replies to the first eligible vote against you "
            "in that day, including one in the first poll. As a citizen, if a player marked "
            "mafia is available, you only reply to a marked player.\n"
            "• Follow a player copies that player's next vote. The stop list still applies to the target.\n"
            "• Vote with others votes for your target on the next new vote against them, whoever casts it.\n"
            "• Jail together reacts to the vote that clinches the selected target. The server may close the form first.\n\n"
            "To change targets, stop voting with Stop or the emergency key.\n\n"
            "In Twilight Alley, you can still vote at zero reputation until the day closes or you leave play. "
            "Players awaiting jail are excluded as targets. You can still follow their votes.\n\n"
            "Select a player under Finish off and press Schedule finish. The app schedules one action "
            "near the end of the current turn and shows the time on your computer’s clock. The boss turn lasts one minute. "
            "Other night turns last two minutes. If the tracker missed the opening, "
            "it estimates the start from the log and marks the send time as approximate.\n\n"
            "Set a negative offset to act earlier or a positive one to act later. "
            "Scroll in 20 ms steps. Reset time restores the automatic offset. It is −2000 ms "
            "at night. An estimated start adds one second of lead time. A manual offset lasts until you leave this mode. "
            "The turn may close early. Check the Finish off card for the result.\n\n"
            "If the automatic send time has passed and the day is still open, press Finish now. "
            "The app checks the form and log again. An expired plan never triggers this action.\n\n"
            "The app cancels the action if the turn closes. Once you act, the controls reopen on your next available turn. "
            "You can also cancel with Stop or the emergency key."
        ),
        "antiafk": (
            "Tick the chat messages you want to use, set the send interval and press Start. "
            "The app sends the first message right away, then picks from the ticked messages at that interval.\n\n"
            "Use Stop or the emergency key before changing the interval or editing the list. "
            "Saved edits stay in the list when you leave this mode."
        ),
        "antifreeze": (
            "Add fixed messages and press Start. The app sends them when a new boss turn appears in the log. "
            "Up to two messages are sent per turn. The app waits between turns and outside a party.\n\n"
            "For a commissioner or sergeant, enable the new-check announcement. The app reads newly visible roles "
            "from the game field and posts to[nickname] role. The optional partner whisper has priority over fixed messages. "
            "It is sent only to an identified city role, including the boss's child. Citizen results are skipped when a ninja may be present.\n\n"
            "Use {nick} and {role} in templates. private {role} or private роль whispers the role to the check. "
            "private[Nick] text addresses a named player. Double-click a saved message to edit it. "
            "Stop and the emergency key stop sending in all windows. The separate replies tool responds to other players."
        ),
        "findfreeze": (
            "Auto-follow opens your current party first. Outside a party, it looks for your displayed nickname in the latest "
            "active parties with a boss, then picks the newest eligible party if you are not listed.\n\n"
            "Choose a party from the list or enter its number and press Enter or ✓. Choose a turn to see its freeze summary. "
            "Manually choosing a party or turn pauses Auto-follow. Check Auto-follow to resume it.\n\n"
            "The candidate list updates through the commissioner turn. A player who may have died while frozen is marked in the summary. "
            "The turn in which the boss is jailed preserves its last candidates. Green marks a single confirmed active freeze. "
            "Hover over the summary to scroll through long text. Copy the full summary or just the to[nickname] addresses in the second row."
        ),
        "calc": (
            "The table shows daytime lives in Twilight Alley. Calc follows your party first. "
            "After leaving, you can still watch that party while it is listed. "
            "Choose a party from the list or enter its number and press Enter or ✓ to open its log. "
            "The chosen party stays open after it ends. Reopen Calc to resume automatic selection.\n\n"
            "A bold italic zero means the player is awaiting jail. #, 🕒 and 🪦 mark jail, timeout and death. "
            "The role appears when the log reveals it. Select a player to add or remove a personal mark; "
            "the same mark is shown in Live log for that party."
        ),
        "livelog": (
            "Live log brings together the public chat, game events and player roster. Automatic selection "
            "switches to each new party you join. If you have several in progress, it follows the one that "
            "started most recently. To keep watching one party after it finishes, pick it from the "
            "list or enter its number or log link and press Enter or ✓.\n\n"
            "Expand Players to see states and revealed roles. Filter by nicknames or aliases separated by commas. "
            "On Twilight Alley you can show lives, including zero while a player awaits jail. "
            "Use the freeze option to see confirmed and possible freezes. Select the role button on a player "
            "card to add or remove a personal citizen, mafia, maniac or yakuza mark. Known roles color the entire card, "
            "departed players have a separate background, and snowflakes indicate freeze evidence. Marks are saved on this device "
            "for each party and are separate from roles revealed by the log.\n\n"
            "Important statements are highlighted in red. Only important filters the transcript. "
            "The live feed follows new messages at the bottom. Scroll up to read older messages, then "
            "use New messages to return to the bottom. Archived logs open at the beginning."
        ),
    },
    "ru": {
        "prefire": (
            "Войдите в партию, выберите режим и цель, затем нажмите «Автоголос». "
            "Приложение дождётся, когда можно будет проголосовать за выбранного игрока.\n\n"
            "• «Один раз» — один голос, затем остановка.\n"
            "• «Повторять» — голос за того же игрока при каждом новом голосовании.\n"
            "• «Очередь целей» — перед добавлением выберите ход. Сработает первая подходящая строка, "
            "остальные дождутся своего хода. Ночные действия зависят от вашей роли.\n\n"
            "Стоп-лист общий для всех ходов. Защита по умолчанию выключена для всех ролей. "
            "Включайте её отдельно в карточке нужного режима. Включённый режим пропускает цели из списка. "
            "Нажмите «Изменить», чтобы настроить автопополнение, "
            "очистить список или отменить очистку. "
            "Вскрытия могут быть ложными. ВДБ и ВСБ относятся к мирным. Стоп-лист пропускает ход в них "
            "даже при ручной отметке. В карточке добива видно, когда роль определена по проверке из чата.\n\n"
            "Дневные режимы реагируют на новые голоса. Остановка после одного хода или в конце дня.\n"
            "• «Антидобив» защищает выбранного игрока. По умолчанию учитывает последние шесть секунд. "
            "Сравняет только при угрозе посадки. Приоритет у отметки «Мафия» в живом логе.\n"
            "• «Автоответ» можно включить ещё до начала дня. Он ответит на первый доступный голос против вас "
            "в ближайший день, включая голос в первом обновлении. Если вы за честных "
            "и доступна отмеченная мафия, ответ возможен только в отмеченного мафиози.\n"
            "• «Ход за игроком» повторяет его следующий голос с проверкой цели по стоп-листу.\n"
            "• «Ход в игрока» ждёт первый новый голос в выбранную цель и сразу голосует в неё, если защита разрешает ход.\n"
            "• «Досадить вместе» реагирует на закрывающий голос в выбранного игрока. Сервер может успеть закрыть форму.\n\n"
            "Чтобы сменить цели, нажмите «Стоп» или клавишу остановки.\n\n"
            "На Сумраке при нулевой репутации вы ещё можете ударить, пока день открыт и вы в игре. "
            "За игроком, ожидающим посадки, можно повторить ход. Направить удар в него помощник не даст.\n\n"
            "В разделе «Добив» выберите игрока и нажмите «Запланировать». Приложение запланирует одно действие ближе к концу "
            "текущего хода и покажет время по часам компьютера. Ход босса длится минуту, остальные ночные ходы — две минуты. "
            "Если трекер пропустил начало хода, он оценит его по логу "
            "и пометит время отправки как приблизительное.\n\n"
            "Отрицательное смещение сдвигает ход раньше, положительное — позже. "
            "Прокрутка меняет смещение на 20 мс за шаг. Кнопка «Сбросить время» вернёт автоматическое смещение "
            "−2000 мс. При расчёте начала по логу добавляется секунда запаса. "
            "Ручное смещение действует до выхода из режима. Время отправки и результат видны в карточке «Добив».\n\n"
            "Если время автоматической отправки прошло, а день ещё открыт, нажмите «Добить сейчас». "
            "Помощник заново проверит форму и лог. Просроченный план сам по себе голос не отправляет.\n\n"
            "При досрочном закрытии хода запланированная отправка отменяется. После отправки кнопки появятся на следующем доступном ходу. "
            "Отменить отправку также можно кнопкой «Стоп» или клавишей остановки."
        ),
        "antiafk": (
            "Отметьте нужные сообщения, задайте интервал и нажмите «Старт». "
            "Первое сообщение уйдёт сразу. Дальше приложение будет выбирать из отмеченных сообщений.\n\n"
            "Остановите отправку, чтобы изменить интервал или список. "
            "Кнопка «Изменить» открывает список. Сохранённые правки останутся после выхода из режима."
        ),
        "antifreeze": (
            "Добавьте фиксированные сообщения и нажмите «Старт». Отправка начинается при появлении нового хода босса в логе. "
            "За ход отправляется до двух сообщений. Между ходами и вне партии программа ждёт.\n\n"
            "Для комиссара и сержанта включите отправку новой проверки. Программа читает видимые роли на игровом поле "
            "и пишет to[ник] роль. Шёпот напарника имеет приоритет перед фиксированными сообщениями. "
            "Он доступен для распознанных мирных ролей, включая внебрачное дитя босса. При возможном ниндзя шёпот честному пропускается.\n\n"
            "В шаблонах доступны {nick} и {role}. private {role} или private роль шепчет роль проверенному. "
            "private[Ник] текст адресует шёпот выбранному игроку. Для редактирования сохранённого сообщения нажмите на него дважды. "
            "«Стоп» и экстренная клавиша останавливают отправку. Отдельный раздел ответов реагирует на других игроков."
        ),
        "findfreeze": (
            "Автопереход в первую очередь открывает вашу текущую партию. Вне партии он выбирает самую свежую из идущих "
            "партий с боссом, в составе которых есть ваш игровой ник. Если вас нет в списках, открывается самая свежая "
            "партия с боссом.\n\n"
            "Выберите партию из списка или введите её номер и нажмите Enter или ✓. Выберите ход, чтобы посмотреть сводку мороза. "
            "Ручной выбор партии или хода приостанавливает автопереход. Чтобы продолжить, включите его снова.\n\n"
            "Список кандидатов обновляется и на ходе комиссара. В сводке отмечаются игроки, которые могли погибнуть в морозе. "
            "В ходе, на котором посадили босса, остаётся его последний список кандидатов. Зелёным отмечается единственный подтверждённый действующий мороз. "
            "Наведите курсор на сводку, чтобы прокрутить длинный текст. Скопируйте сводку целиком или только адресатов to[ник] из второй строки."
        ),
        "calc": (
            "Таблица показывает дневные жизни игроков Сумеречного переулка. "
            "Калькулятор в первую очередь следит за вашей партией. После выхода её можно смотреть, пока она есть в списке. "
            "Выберите партию из списка "
            "или введите её номер и нажмите Enter или ✓. Выбранная партия остаётся открытой после завершения. "
            "Чтобы возобновить автоподбор, откройте режим заново.\n\n"
            "Ноль полужирным курсивом означает, что игрок ждёт посадки. # означает посадку, 🕒 — тайм-аут, 🪦 — смерть. "
            "Роль видна, если она раскрыта в логе. Нажмите на игрока, чтобы поставить или снять личную метку; "
            "она появится и в живом логе этой партии."
        ),
        "livelog": (
            "В «Живом логе» видны публичные реплики, события партии и состав игроков. Автовыбор открывает "
            "каждую вашу новую партию. Если вы играете в нескольких партиях одновременно, откроется та, "
            "которая началась последней. Чтобы партия осталась открытой после завершения, выберите её "
            "из списка или введите номер либо ссылку на лог и нажмите Enter или ✓.\n\n"
            "Раскройте «Игроки», чтобы увидеть статусы и раскрытые роли. В фильтр можно вписать несколько "
            "ников или псевдонимов через запятую. В партиях Сумеречного переулка можно вывести дневные "
            "жизни, включая ноль у игрока, который ждёт посадки. Отметка мороза показывает подтверждённый или возможный мороз. "
            "Нажмите кнопку роли на карточке, чтобы поставить или снять метку мира, мафии, маньяка или якудзы. "
            "Цвет всей карточки показывает известную роль или личную метку. Карточки выбывших выделены фоном, "
            "а снежинки отмечают подтверждённый или возможный мороз. "
            "Метки сохраняются на этом устройстве отдельно для каждой партии и отличаются от роли, раскрытой в логе.\n\n"
            "Важные реплики выделены красным. Галочка «Только важные» фильтрует сообщения. "
            "Во время партии лента следует за новыми сообщениями. Прокрутите её вверх, чтобы прочитать историю, "
            "а затем нажмите «К новым сообщениям», чтобы вернуться в конец. Архивный лог открывается с начала."
        ),
    },
}

MESSAGE_EDITOR_HELP = {
    "en": (
        'Keep square brackets around the list and double quotes around each message. '
        'Put commas between messages. Each message can contain up to 255 characters.\n\n'
        '["Hello", "Still here"]\n\n'
        'Save writes the list. Cancel discards unsaved edits.'
    ),
    "ru": (
        'Оставьте квадратные скобки вокруг списка и двойные кавычки вокруг каждого сообщения. '
        'Разделяйте сообщения запятыми. В каждом сообщении может быть до 255 символов.\n\n'
        '["Привет", "Я здесь"]\n\n'
        '«Сохранить» записывает список. «Отмена» закрывает редактор без сохранения правок.'
    ),
}
