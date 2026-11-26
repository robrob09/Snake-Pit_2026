DEFAULT_HELP_MODE_KEY = "prefire"

HELP_CONTENT = {
    "prefire": {
        "title": "Prefire",
        "introduction": (
            "SnakePit helps you prepare a vote in advance.\n\n"
            "Choose a target mode, select the target or targets, then press Start.\n"
            "When the vote window appears in the game, SnakePit will vote automatically "
            "according to the selected mode.\n\n"
            "SnakePit works only while you are in a party.\n"
            "To change targets after Start, press Stop first.\n"
            "Use the Emergency key if you need to stop the process immediately."
        ),
        "description": (
            "Prefire is the main automatic voting mode in SnakePit.\n"
            "Inside Prefire, you can choose one of three target modes depending on your goal."
        ),
        "how_to": [
            "Choose target mode A, B, or C on the session page.",
            "Select one target (A/B) or build a queue of targets (C).",
            "Press Start.",
            "SnakePit waits for the vote window and votes automatically.",
            "Press Stop or use the Emergency key when you need to stop.",
        ],
        "target_modes": [
            {
                "title": "Single once (A)",
                "description": (
                    "Use this target mode when you want to vote for one selected player one time.\n"
                    "After a successful vote, SnakePit stops automatically."
                ),
                "how_to": [
                    "Select Single once (A).",
                    "Choose one target.",
                    "Press Start.",
                    "SnakePit will wait for the vote window.",
                    "When the selected target is available, SnakePit votes once and stops.",
                ],
                "faq": [
                    (
                        "Why did SnakePit stop after voting?",
                        "This is expected. Single once (A) is made for one successful vote only.",
                    ),
                    (
                        "Can I change the target after pressing Start?",
                        "No. Press Stop first, then choose another target.",
                    ),
                    (
                        "What happens if the target is not available in the vote window?",
                        "SnakePit keeps waiting until the selected target appears as a valid vote option.",
                    ),
                    (
                        "Why is Start disabled?",
                        "Start is available only when you are in a party and the process is not already running.",
                    ),
                ],
            },
            {
                "title": "Single loop (B)",
                "description": (
                    "Use this target mode when you want to keep voting for the same player "
                    "every time voting becomes available.\n"
                    "SnakePit keeps running until you stop it."
                ),
                "how_to": [
                    "Select Single loop (B).",
                    "Choose one target.",
                    "Press Start.",
                    "SnakePit will vote for this target whenever the vote window is available.",
                    "Press Stop or use the Emergency key to finish.",
                ],
                "faq": [
                    (
                        "Does this mode stop after one vote?",
                        "No. Single loop (B) keeps running after a successful vote.",
                    ),
                    (
                        "When should I use this mode?",
                        "Use it when the same target should be selected repeatedly.",
                    ),
                    (
                        "Can I change the target while it is running?",
                        "No. Press Stop first, then select another target.",
                    ),
                    (
                        "What happens if I leave the party?",
                        "SnakePit stops because voting is only available inside a party.",
                    ),
                ],
            },
            {
                "title": "Multiple targets (C)",
                "description": (
                    "Use this target mode when you want to prepare a queue of targets.\n"
                    "SnakePit votes for them one by one and stops when the queue is complete."
                ),
                "how_to": [
                    "Select Multiple targets (C).",
                    "Choose a target and press Add.",
                    "Repeat until the queue is ready.",
                    "Use the trash button to remove a target before starting.",
                    "Press Start.",
                    "SnakePit votes for the current target, then moves to the next one.",
                    "When all targets are completed, SnakePit stops automatically.",
                ],
                "faq": [
                    (
                        "How do I remove a target from the queue?",
                        "Use the trash button next to the target before pressing Start.",
                    ),
                    (
                        "What does the bold target mean?",
                        "The bold target is the current target SnakePit is waiting to vote for.",
                    ),
                    (
                        "Why can't I edit the queue after Start?",
                        "The queue is locked while SnakePit is running to prevent accidental changes.",
                    ),
                    (
                        "What does Reset do?",
                        "Reset clears the selected targets and stops the current setup.",
                    ),
                    (
                        "Does this mode stop automatically?",
                        "Yes. Multiple targets (C) stops after all targets in the queue are voted.",
                    ),
                ],
            },
        ],
        "faq": [
            (
                "What does Prefire do?",
                "Prefire waits for the vote window and applies your selected target mode automatically.",
            ),
            (
                "Can I change targets after pressing Start?",
                "No. Press Stop first, then change targets or queue configuration.",
            ),
            (
                "Is Prefire available outside a party?",
                "No. Prefire controls work only when you are in a party.",
            ),
        ],
        "common_faq": [
            (
                "Why are controls disabled?",
                "Some controls are disabled when you are not in a party or when "
                "SnakePit is already running.",
            ),
            ("What does Stop do?", "Stop ends the current process safely."),
            (
                "What does the Emergency key do?",
                "The Emergency key stops the process immediately. You can change the key in the app.",
            ),
            (
                "What is Refresh interval?",
                "It controls how often SnakePit checks the current game state. "
                "The default value is usually enough.",
            ),
            (
                "Do I need to keep the app open?",
                "Yes. SnakePit must stay open while it is waiting to vote.",
            ),
            (
                "Can I use SnakePit outside a party?",
                "No. Target controls are available only when you are in a party.",
            ),
        ],
    },
    "finishoff": {
        "title": "FinishOff",
        "introduction": "FinishOff schedules one vote near the estimated end of the current game day.",
        "how_to": [
            "Open Modes and choose FinishOff during the day.",
            "Select a target and set the time offset in milliseconds. Negative values aim before the estimated end and positive values aim after it.",
            "Press Start. The scheduled click time is shown in your local time zone.",
            "Use Stop or the Emergency key to cancel the scheduled vote.",
        ],
        "faq": [
            (
                "What does Reset to default do?",
                "It restores the automatic offset of −2000 ms for a live start or −3000 ms for an estimated start.",
            ),
            (
                "What happens if the day ends early?",
                "FinishOff checks the current day and the voting form. When it detects the day has ended, it cancels the click.",
            ),
        ],
    },
    "antiafk": {
        "title": "AntiAFK",
        "introduction": (
            "AntiAFK sends a selected chat phrase from time to time while you are in game.\n\n"
            "Choose one or more messages, set the send interval, then press Start.\n"
            "Use Stop or the Emergency key when you need to finish."
        ),
        "description": (
            "AntiAFK is a separate mode for occasional automatic chat messages."
        ),
        "how_to": [
            "Open Modes and choose AntiAFK.",
            "Keep the messages you want checked.",
            "Set Send interval.",
            "Press Start.",
            "Press Stop or use the Emergency key to finish.",
        ],
        "faq": [
            (
                "Why is Start disabled?",
                "Start is available only in game and when at least one message is selected.",
            ),
            (
                "Can I edit messages while AntiAFK is running?",
                "No. Stop AntiAFK first, then change the selected messages or interval.",
            ),
            (
                "What does Refresh interval do here?",
                "It is the shared app refresh setting. It does not change your selected messages.",
            ),
        ],
    },
    "antifreeze": {
        "title": "AntiFreeze",
        "introduction": (
            "AntiFreeze repeatedly sends one selected chat message at a short interval while you are in game."
        ),
        "how_to": [
            "Open Modes and choose AntiFreeze.",
            "Enter one chat message.",
            "Set Send interval from 200 ms to 1000 ms.",
            "Press Start.",
            "Press Stop or use the Emergency key to finish.",
        ],
        "faq": [
            (
                "Why is Start disabled?",
                "Start is available only in game, when AntiFreeze is not running, and when the message field is not empty.",
            ),
            (
                "What is the message length limit?",
                "The message must be no longer than 255 characters.",
            ),
            (
                "Does Stop clear the message?",
                "No. Stop and Emergency Stop keep the message so you can start again quickly.",
            ),
            (
                "What does Reset do?",
                "Reset clears the message field and the current status text.",
            ),
        ],
    },
    "findfreeze": {
        "title": "FindFreeze",
        "introduction": "FindFreeze shows who may have been frozen by the boss using the current party log.",
        "how_to": [
            "Open Modes and choose FindFreeze.",
            "Choose a turn to review it. Enable Автопереход to follow new turns.",
            "Use the copy button to copy the Russian summary for the selected day.",
        ],
    },
    "calc": {
        "title": "Calc",
        "introduction": "Calc показывает дневные жизни игроков Сумеречного переулка.",
        "how_to": [
            "Откройте Modes → Calc. Пункт «Авто» сначала выбирает вашу текущую партию Сумрака.",
            "Чтобы следить за другой партией, выберите её по номеру. Ручной выбор хранится до возврата в «Авто» или выхода из аккаунта.",
            "Жирный ноль означает ожидание посадки. Решётка, часы и гроб обозначают подтверждённое выбывание.",
        ],
    },
}
