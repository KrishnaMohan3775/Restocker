"""Login rate limiting (sliding window, in memory, thread-safe).

The deployment serves the API from ONE process (waitress, threaded), so in-process counters are exact.
If the backend is ever scaled to several processes or instances, move these counters to a shared store.

Policy (limits configurable, see deployment.py):
  POST /api/auth/login       attempts per client IP per window, and FAILED attempts per (IP, e-mail) —
                             keyed by IP too, so nobody can lock a real account out from elsewhere.
  POST /api/auth/demo-login  attempts per client IP per (short) window.
Exceeding a limit answers 429 with a Retry-After header; the request is not processed.
"""

import threading
import time
from collections import defaultdict, deque

from flask import current_app, request

from db_utils import ApiError


class RateLimited(ApiError):
    def __init__(self, retry_after):
        super().__init__(429, f"Too many attempts. Try again in {retry_after} seconds.")
        self.retry_after = retry_after


class SlidingWindow:
    def __init__(self):
        self._hits = defaultdict(deque)
        self._lock = threading.Lock()

    def _prune(self, q, now, window):
        while q and q[0] <= now - window:
            q.popleft()

    def retry_after(self, key, limit, window):
        """Seconds until another hit is allowed under `limit` per `window`, or 0 when allowed now."""
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            self._prune(q, now, window)
            if len(q) < limit:
                return 0
            return max(1, int(q[0] + window - now) + 1)

    def hit(self, key, window):
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            self._prune(q, now, window)
            q.append(now)

    def reset(self):
        with self._lock:
            self._hits.clear()


LIMITER = SlidingWindow()


def client_ip():
    # With TRUST_PROXY=true the app is wrapped in ProxyFix (one hop), so remote_addr is the real client.
    return request.remote_addr or "unknown"


def _guard(key, limit, window):
    wait = LIMITER.retry_after(key, limit, window)
    if wait:
        current_app.logger.warning("rate limit reached for %s", key.split("|")[0])
        raise RateLimited(wait)


def check_login(email):
    cfg, ip = current_app.config, client_ip()
    window = cfg["LOGIN_RATE_WINDOW_SECONDS"]
    _guard(f"login-ip|{ip}", cfg["LOGIN_ATTEMPTS_PER_IP"], window)
    _guard(f"login-fail|{ip}|{str(email or '').strip().lower()}", cfg["LOGIN_FAILURES_PER_ACCOUNT_IP"], window)
    LIMITER.hit(f"login-ip|{ip}", window)


def record_login_failure(email):
    cfg = current_app.config
    LIMITER.hit(f"login-fail|{client_ip()}|{str(email or '').strip().lower()}", cfg["LOGIN_RATE_WINDOW_SECONDS"])


def check_demo_login():
    cfg, ip = current_app.config, client_ip()
    window = cfg["DEMO_LOGIN_WINDOW_SECONDS"]
    _guard(f"demo-ip|{ip}", cfg["DEMO_LOGIN_ATTEMPTS_PER_IP"], window)
    LIMITER.hit(f"demo-ip|{ip}", window)
