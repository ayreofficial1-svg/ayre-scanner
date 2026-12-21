"""Mobile API controls for the single gthread worker. No cookie authentication."""

import ipaddress
import logging
import math
import os
import threading
import time
from collections import Counter, OrderedDict

from auth import firebase_app

log = logging.getLogger(__name__)
_MODE = os.getenv("APP_CHECK_MODE", "monitor").strip().lower()
if _MODE not in {"off", "monitor", "enforce"}:
    raise ValueError("APP_CHECK_MODE must be off, monitor or enforce")
_APP_IDS = {s.strip() for s in os.getenv("APP_CHECK_APP_IDS", "").split(",") if s.strip()}
# Railway's public edge supplies X-Real-IP. Never use client-supplied forwarding
# headers behind an untrusted proxy or on a directly exposed local listener.
_TRUST_EDGE = os.getenv(
    "APP_TRUST_RAILWAY_EDGE", "true" if os.getenv("RAILWAY_SERVICE_ID") else "false"
).lower() in {"1", "true", "yes"}


def client_address(request):
    if _TRUST_EDGE:
        try:
            return str(ipaddress.ip_address(request.headers.get("X-Real-IP", "")))
        except ValueError:
            pass
    return request.remote_addr or "unknown"


class RateLimit:
    """Bounded token buckets. Return seconds to wait, or zero when admitted."""

    def __init__(self, name, default_per_minute, burst):
        per_minute = int(os.getenv(name, str(default_per_minute)))
        if per_minute <= 0:
            raise ValueError(f"{name} must be positive")
        self.rate = per_minute / 60
        self.capacity = min(burst, per_minute)
        self.entries = OrderedDict()
        self.lock = threading.Lock()

    def wait(self, key):
        with self.lock:
            now = time.monotonic()
            credits, then = self.entries.pop(key, (self.capacity, now))
            credits = min(self.capacity, credits + (now - then) * self.rate)
            delay = math.ceil((1 - credits) / self.rate) if credits < 1 else 0
            self.entries[key] = (credits if delay else credits - 1, now)
            if len(self.entries) > 20000:
                self.entries.popitem(last=False)
            return delay


# Shared networks need more headroom than a single signed-in account.
addresses = RateLimit("APP_IP_PER_MINUTE", 600, 120)
accounts = RateLimit("APP_UID_PER_MINUTE", 120, 40)
writes = RateLimit("APP_WRITE_PER_MINUTE", 12, 6)

_counts = Counter()
_counts_lock = threading.Lock()
_next_report = 0.0


def verify_app_check(token):
    """Report aggregate coverage without user identifiers or tokens."""
    global _next_report
    if _MODE == "off":
        return None
    status = "missing"
    if token:
        try:
            from firebase_admin import app_check
            app = firebase_app.get_app()
            if app is None:
                status = "unavailable"
            else:
                claims = app_check.verify_token(token, app=app)
                app_id = claims.get("app_id")
                permitted = app_id and (not _APP_IDS or app_id in _APP_IDS)
                status = "verified" if permitted else "invalid"
        except ValueError:
            status = "invalid"
        except Exception:
            status = "unavailable"
    with _counts_lock:
        _counts[status] += 1
        now = time.monotonic()
        if now >= _next_report:
            log.warning("Mobile App Check mode=%s counts=%s", _MODE, dict(_counts))
            _next_report = now + 300
            _counts.clear()
    if _MODE == "enforce" and status != "verified":
        if status == "unavailable":
            return 503, "app_check_unavailable", "App verification temporarily unavailable"
        # A 401 would tell the app to log out a perfectly valid Firebase user.
        return 403, "app_check_required", "App verification required"
    return None
