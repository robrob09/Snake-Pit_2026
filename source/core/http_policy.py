from datetime import timezone
from email.utils import parsedate_to_datetime
from http.client import RemoteDisconnected
import socket
from threading import Lock
import time

import requests
from urllib3 import exceptions as urllib3_errors


def transport_error(exc):
    pending = [exc]
    causes = set()
    while pending:
        error = pending.pop()
        if not isinstance(error, BaseException) or id(error) in causes:
            continue
        causes.add(id(error))
        pending.extend((error.__cause__, error.__context__, getattr(error, "reason", None), *error.args))
        if isinstance(error, (requests.exceptions.ProxyError, urllib3_errors.ProxyError)):
            return "proxy", "proxy connection failed"
        if isinstance(error, (requests.exceptions.SSLError, urllib3_errors.SSLError)):
            return "tls", "TLS connection or certificate verification failed"
        if isinstance(error, requests.ConnectTimeout) or type(error) is urllib3_errors.ConnectTimeoutError:
            return "connect_timeout", "connection timed out"
        if isinstance(error, (requests.ReadTimeout, urllib3_errors.ReadTimeoutError)):
            return "read_timeout", "server response timed out"
        if isinstance(error, socket.gaierror) or type(error).__name__ == "NameResolutionError":
            return "dns", "DNS lookup failed"
        if isinstance(error, ConnectionRefusedError):
            return "refused", "connection refused"
        if isinstance(error, (ConnectionResetError, ConnectionAbortedError, RemoteDisconnected)):
            return "disconnected", "connection closed before the response completed"
    if isinstance(exc, (requests.exceptions.TooManyRedirects, requests.exceptions.InvalidURL, ValueError)):
        return "redirect", "invalid HTTP redirect or redirect limit reached"
    return "transport", "HTTP connection failed"


def retry_after_seconds(value):
    if not value:
        return 0
    try:
        value = value.strip()
        if value.isascii() and value.isdecimal():
            return min(int(value), 2_147_483_647)
        stamp = parsedate_to_datetime(value)
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return max(0, stamp.timestamp() - time.time())
    except (TypeError, ValueError, OverflowError):
        return 0


class RequestBackoff:
    def __init__(self):
        self._lock = Lock()
        self._failures = {}
        self._site_until = 0.0

    def remaining(self, endpoint):
        with self._lock:
            _, until = self._failures.get(endpoint, (0, 0.0))
            return max(0.0, max(until, self._site_until) - time.monotonic())

    def fail(self, endpoint, *, status=None, retry_after=0):
        with self._lock:
            count, until = self._failures.get(endpoint, (0, 0.0))
            count = min(5, count + 1)
            delay = max(0.25 * 2**count, retry_after, 2 if status == 429 else 0)
            now = time.monotonic()
            # A second in-flight request can fail during a longer Retry-After.
            self._failures[endpoint] = count, max(until, now + delay)
            if status in (429, 503):
                self._site_until = max(self._site_until, now + delay)
            return max(delay, until - now, self._site_until - now)

    def success(self, endpoint, started_at):
        with self._lock:
            _, until = self._failures.get(endpoint, (0, 0.0))
            if started_at >= until:
                self._failures.pop(endpoint, None)
