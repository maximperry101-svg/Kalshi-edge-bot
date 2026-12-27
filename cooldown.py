"""Per-host retries happen on later polls, never by sleeping on a quote."""
from threading import Lock
from urllib.parse import urlsplit
import random
import time
import requests

_lock = Lock()
_hosts = {}


def get(client, url, **kwargs):
    host = urlsplit(url).hostname
    with _lock:
        if time.monotonic() < _hosts.get(host, (0, 0))[1]:
            raise requests.RequestException("Feed cooling down")
    response = client.get(url, **kwargs)
    code = response.status_code
    if not isinstance(code, int):
        return response
    with _lock:
        n, until = _hosts.get(host, (0, 0))
        now = time.monotonic()
        if code == 429 or 500 <= code < 600:
            try:
                retry = min(3600, max(0, int(response.headers.get("Retry-After", 0))))
            except (ValueError, TypeError):
                retry = 0
            delay = max(2 ** min(n+1, 6), retry) + random.uniform(0, 1)
            _hosts[host] = n+1, max(until, now+delay)
        else:
            if now >= until and code == 200:
                _hosts.pop(host, None)
            return response
    response.close()
    raise requests.RequestException("Feed temporarily unavailable")
