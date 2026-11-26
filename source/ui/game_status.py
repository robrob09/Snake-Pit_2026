def set_game_status(label, in_game, ping_ms=None):
    color = "#1b5e20" if in_game else "#8a6d00"
    stylesheet = f"color: {color}; font-weight: 600;"
    if label.styleSheet() != stylesheet:
        label.setStyleSheet(stylesheet)
    text = "In game" if in_game else "Not in game"
    if ping_ms is not None:
        text += f" · Ping {round(ping_ms)} ms"
    elif in_game:
        text += " · Ping —"
    label.setText(text)
