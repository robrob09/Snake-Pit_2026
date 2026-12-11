DEFAULT_HELP_MODE_KEY = "prefire"

HELP_CONTENT = {
    "en": {
        "prefire": (
            "Join a party, choose a voting mode and a target, then press Start. "
            "The app waits until it can vote for that player.\n\n"
            "• Single once (A) sends one vote and stops.\n"
            "• Single loop (B) votes for the same player each time voting opens.\n"
            "• Multiple targets (C) votes in order. Use Add to build the queue. "
            "The app stops after the last target.\n\n"
            "To change targets, stop voting with Stop or the emergency key."
        ),
        "finishoff": (
            "When you can act, choose a target and press Start. The app schedules one action "
            "near the end of the current turn and shows the time on your computer’s clock. The boss turn lasts one minute. "
            "Other night turns last two minutes. If the tracker missed the opening, "
            "it estimates the start from the log and marks the send time as approximate.\n\n"
            "Set a negative offset to act earlier or a positive one to act later. "
            "Scroll in 20 ms steps. Reset offset restores −2000 ms for an observed start and −3000 ms for "
            "an estimated start. A manual offset lasts until you leave this mode.\n\n"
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
            "Type a chat message of up to 255 characters, set the send interval and press Start. "
            "The app repeats that message during play, pauses on the square and resumes in your next party.\n\n"
            "Stop and the emergency key keep the draft so you can start again. "
            "Reset clears the message."
        ),
        "findfreeze": (
            "Auto-follow opens your current party first. Outside a party, it looks for your displayed nickname in the latest "
            "active parties with a boss, then picks the newest eligible party if you are not listed.\n\n"
            "Choose a party from the list or enter its number and press Enter or ✓. Choose a turn to see its freeze summary. "
            "Manually choosing a party or turn pauses Auto-follow until you reopen FindFreeze.\n\n"
            "The candidate list updates through the commissioner turn. A player who may have died while frozen is marked in the summary. "
            "The turn in which the boss is jailed preserves its last candidates. Green marks a single confirmed active freeze. "
            "Hover over the summary to scroll through long text. The copy button copies the full summary."
        ),
        "calc": (
            "The table shows daytime lives in Twilight Alley. Calc follows your party first. "
            "After leaving, you can still watch that party while it is listed. "
            "Choose a party from the list or enter its number and press Enter or ✓ to open its log. "
            "The chosen party stays open after it ends. Reopen Calc to resume automatic selection.\n\n"
            "A bold italic zero means the player is awaiting jail. #, 🕒 and ⚰ mark jail, timeout and death. "
            "The role appears when the log reveals it."
        ),
    },
    "ru": {
        "prefire": (
            "Войдите в партию, выберите режим голосования и цель, затем нажмите «Старт». "
            "Приложение дождётся, когда можно будет проголосовать за выбранного игрока.\n\n"
            "• «Один раз» — один голос, затем остановка.\n"
            "• «Повторять» — голос за того же игрока при каждом новом голосовании.\n"
            "• «Очередь целей» — голоса по порядку. Нажимайте «Добавить», чтобы собрать очередь. "
            "После последней цели голосование остановится.\n\n"
            "Чтобы сменить цели, нажмите «Стоп» или клавишу остановки."
        ),
        "finishoff": (
            "Когда ход доступен, выберите цель и нажмите «Старт». Приложение запланирует одно действие ближе к концу "
            "текущего хода и покажет время по часам компьютера. Ход босса длится минуту, остальные ночные ходы — две минуты. "
            "Если трекер пропустил начало хода, он оценит его по логу "
            "и пометит время отправки как приблизительное.\n\n"
            "Отрицательное смещение сдвигает ход раньше, положительное — позже. "
            "Прокрутка меняет смещение на 20 мс за шаг. Кнопка «Вернуть» установит −2000 мс при замере начала хода "
            "и −3000 мс при расчёте по логу. "
            "Ручное смещение действует до выхода из режима.\n\n"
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
            "Введите сообщение длиной до 255 символов, задайте интервал и нажмите «Старт». "
            "Приложение повторяет сообщение во время партии. На площади отправка приостанавливается и возобновляется в вашей следующей партии.\n\n"
            "Кнопка «Стоп» и клавиша остановки сохраняют введённый текст. «Сбросить» очищает поле."
        ),
        "findfreeze": (
            "Автопереход в первую очередь открывает вашу текущую партию. Вне партии он выбирает самую свежую из идущих "
            "партий с боссом, в составе которых есть ваш игровой ник. Если вас нет в списках, открывается самая свежая "
            "партия с боссом.\n\n"
            "Выберите партию из списка или введите её номер и нажмите Enter или ✓. Выберите ход, чтобы посмотреть сводку мороза. "
            "Ручной выбор партии или хода отключает автопереход до повторного открытия режима.\n\n"
            "Список кандидатов обновляется и на ходе комиссара. В сводке отмечаются игроки, которые могли погибнуть в морозе. "
            "В ходе, на котором посадили босса, остаётся его последний список кандидатов. Зелёным отмечается единственный подтверждённый действующий мороз. "
            "Наведите курсор на сводку, чтобы прокрутить длинный текст. Кнопка копирования сохраняет всю строку."
        ),
        "calc": (
            "Таблица показывает дневные жизни игроков Сумеречного переулка. "
            "Калькулятор в первую очередь следит за вашей партией. После выхода её можно смотреть, пока она есть в списке. "
            "Выберите партию из списка "
            "или введите её номер и нажмите Enter или ✓. Выбранная партия остаётся открытой после завершения. "
            "Чтобы возобновить автоподбор, откройте режим заново.\n\n"
            "Ноль полужирным курсивом означает, что игрок ждёт посадки. # означает посадку, 🕒 — тайм-аут, ⚰ — смерть. "
            "Роль видна, если она раскрыта в логе."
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
