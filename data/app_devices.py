"""
data/app_devices.py
────────────────────
Registry of mobile-app installs that can receive push notifications.

The Flutter app registers its Firebase Cloud Messaging (FCM) token here via
POST /api/devices/register and removes it via POST /api/devices/unregister.
alerts/push.py reads it to decide who to send to.

Entry schema (JSON object keyed by token)
─────────────────────────────────────────
  {
    "<fcm token>": {
      "token"        : "<fcm token>",
      "platform"     : "android" | "ios" | "unknown",
      "signals"      : true,             # wants "new signal" pushes
      "app_version"  : "2.0.0" | null,
      "uid"          : "<Firebase uid of the signed-in account> | null",
      "registered_at": "<ISO timestamp>",
      "last_seen_at" : "<ISO timestamp>"
    }
  }

A token is the identity: re-registering the same token updates its
preferences in place rather than adding a duplicate. Tokens FCM reports as
dead are pruned by alerts/push.py through remove_tokens().

Storage is a single JSON file like the other app_*.json stores. A lock guards
the read-modify-write cycle because registrations arrive on Flask request
threads while pushes prune from a background thread.
"""

import threading
import datetime

from config.persistence import atomic_write_json, read_record_map
from config.settings import APP_DEVICES_FILE, PUSH_MAX_DEVICES, PUSH_MAX_DEVICES_PER_UID

_lock = threading.Lock()

_PLATFORMS = {"android", "ios"}


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _valid_token(token: str) -> bool:
    # FCM tokens are ~150-200 chars of URL-safe characters plus ':' — accept a
    # generous range but never whitespace or absurd lengths.
    return (
        isinstance(token, str)
        and 20 <= len(token) <= 4096
        and not any(ch.isspace() for ch in token)
    )


def _load() -> dict[str, dict]:
    return read_record_map(APP_DEVICES_FILE)


def _save(devices: dict[str, dict]) -> None:
    atomic_write_json(APP_DEVICES_FILE, devices, indent=None)


def register_device(
    token: str,
    platform: str = "unknown",
    signals: bool = True,
    app_version: str | None = None,
    uid: str | None = None,
) -> dict | None:
    """
    Create or update a device. Returns the stored entry, or None when the
    token is malformed or the registry is full.
    """
    token = (token or "").strip()
    if not _valid_token(token):
        return None

    platform = (platform or "").strip().lower()
    if platform not in _PLATFORMS:
        platform = "unknown"

    with _lock:
        devices = _load()
        existing = devices.get(token)
        if existing is None and len(devices) >= PUSH_MAX_DEVICES:
            return None
        if uid and (existing or {}).get("uid") != uid:
            count = sum(row.get("uid") == uid for row in devices.values())
            if count >= PUSH_MAX_DEVICES_PER_UID:
                return None
        now = _now_iso()
        entry = {
            "token"        : token,
            "platform"     : platform,
            "signals"      : bool(signals),
            "app_version"  : (str(app_version).strip()[:32] or None) if app_version else None,
            "uid"          : (str(uid)[:128] if uid else None),
            "registered_at": (existing or {}).get("registered_at", now),
            "last_seen_at" : now,
        }
        # The app syncs on every resume. Persist preference, account or
        # version changes immediately, but coalesce unchanged daily heartbeats.
        if existing and str(existing.get("last_seen_at"))[:10] == now[:10]:
            if all(existing.get(k) == v for k, v in entry.items() if k != "last_seen_at"):
                return existing
        devices[token] = entry
        _save(devices)
        return entry


def unregister_device(token: str, uid: str | None = None) -> bool:
    """
    Remove a device. Returns True if it was registered. When [uid] is given,
    a token recorded for a different account is left alone (an entry with no
    recorded uid, from before sign-in existed, may be removed by anyone).
    """
    token = (token or "").strip()
    with _lock:
        devices = _load()
        if token not in devices:
            return False
        owner = devices[token].get("uid")
        if uid and owner and owner != uid:
            return False
        del devices[token]
        _save(devices)
        return True


def remove_uid(uid: str) -> int:
    """
    Drop every device registered to [uid] (all of an account's phones), e.g.
    when the account is deleted. Returns how many were removed.
    """
    uid = (uid or "").strip()
    if not uid:
        return 0
    with _lock:
        devices = _load()
        doomed = [t for t, d in devices.items() if d.get("uid") == uid]
        for token in doomed:
            del devices[token]
        if doomed:
            _save(devices)
        return len(doomed)


def remove_tokens(tokens: list[str]) -> int:
    """Drop several tokens at once (dead tokens reported by FCM). Returns count removed."""
    if not tokens:
        return 0
    with _lock:
        devices = _load()
        removed = 0
        for token in tokens:
            if devices.pop(token, None) is not None:
                removed += 1
        if removed:
            _save(devices)
        return removed


def list_devices(topic: str | None = None) -> list[dict]:
    """
    All registered devices. Pass topic="signals" to keep only those that have
    opted in to new-signal pushes; any other/None returns every device.
    """
    with _lock:
        devices = list(_load().values())
    if topic == "signals":
        devices = [d for d in devices if d.get("signals", True)]
    return devices


def device_count() -> int:
    with _lock:
        return len(_load())
