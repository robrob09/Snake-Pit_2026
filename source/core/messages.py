class Message:
    """A caption and its values, ready to translate when it is shown."""

    def __init__(self, text, **values):
        self.text = text
        self.values = values


REQUEST_ERRORS = {
    "proxy": "Could not connect through the proxy.",
    "tls": "Could not establish a secure connection.",
    "connect_timeout": "Connection timed out.",
    "read_timeout": "The server took too long to respond.",
    "dns": "Could not find the game server.",
    "refused": "The server refused the connection.",
    "disconnected": "The server closed the connection.",
    "redirect": "The server returned an invalid redirect.",
    "transport": "Could not connect to the game server.",
    "backoff": "Retrying after a short pause.",
    "auth": "Sign in again.",
    "older_log": "The site returned an older version of the log.",
}


def request_error(result):
    if code := result.get("http_status"):
        return Message("Server error (HTTP {code}).", code=code)
    label = REQUEST_ERRORS.get(result.get("error_kind"))
    if label is None:
        error = result.get("error", "")
        if error.startswith("response_error:"):
            label = "The server rejected the request."
        elif error in ("party changed before vote", "party changed during refresh", "game location changed before sending"):
            label = "The game location changed."
        else:
            label = "Unexpected reply from the game."
    return Message(label)
