"""
scanner/watchlist.py
────────────────────
Persistent watchlist for stocks with an imminent MACD crossover.

Lifecycle
─────────
  add     : Stock passes C1 + C2, MACD crossover is imminent but hasn't happened.
  promote : On next scan, if the crossover has now occurred, stock moves to signal.
  expire  : Entries older than WATCHLIST_TTL_DAYS (based on added date) are dropped.
  cleanup : Entries where price has fallen below SMA44 are removed intra-scan.

Entry schema (JSON)
───────────────────
  {
    "RELIANCE": {
      "added"     : "2026-04-04",   # ISO date first added to watchlist
      "close"     : 1234.50,        # close price when added
      "sma44"     : 1200.00         # SMA44 when added
    }
  }

Alert log schema (JSON)
────────────────────────
  {
    "RELIANCE": {
      "date"          : "2026-04-04",   # IST date first alerted (bookkeeping,
      "time"          : "10:32:15",     # used only for same-day TTL cleanup —
                                         # this is when the SCAN detected it,
                                         # not necessarily when it became true.
      "close_price"   : 1240.00,
      "trade_ready_at": "2026-04-04T10:24:00+05:30"   # optional; see below
    }
  }

  "trade_ready_at" is the actual Trade Ready timestamp shown to the user:
  the real minute, reconstructed from intraday market data, at which the
  stock first satisfied all conditions — independent of when the scanner
  happened to detect it. It is written once, the first time a symbol is
  newly alerted on a given trading day (see
  scanner/engine.py::_reconstruct_trade_ready_time), and left untouched by
  later scans that same day. It is OMITTED (not faked) when intraday data
  isn't available to determine it.
"""

import datetime
from config.settings import WATCHLIST_FILE, ALERT_LOG_FILE, WATCHLIST_TTL_DAYS
from config.persistence import atomic_write_json, read_record_map

# Fixed UTC+5:30 offset — no pytz/zoneinfo dependency.
# Mirrors main.py's _IST: ensures watchlist/alert-log dates and the
# Trade Ready timestamp are always IST wall-clock, regardless of the
# host timezone (e.g. Railway, which runs UTC).
_IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))


# ── Watchlist I/O ─────────────────────────────────────────────────────────────

# A live scan and a publishing sweep hold main._sweep_run_lock across their
# complete load/evaluate/save cycle. Shadow sweeps read independent copies.
# Abort a write cycle on a broken file so a failed read cannot clear the
# watchlist or reset same-day alert deduplication.
def load_watchlist() -> dict:
    return read_record_map(WATCHLIST_FILE)


def save_watchlist(watchlist: dict) -> None:
    atomic_write_json(WATCHLIST_FILE, watchlist)


# ── Watchlist operations ──────────────────────────────────────────────────────

def clean_watchlist(watchlist: dict) -> dict:
    """
    Remove entries older than WATCHLIST_TTL_DAYS.
    Uses the 'added' date for TTL calculation.
    """
    today  = datetime.datetime.now(_IST).date()
    cutoff = today - datetime.timedelta(days=WATCHLIST_TTL_DAYS)
    cleaned = {}
    for sym, data in watchlist.items():
        added_str = data.get("added", "2000-01-01")
        try:
            added_date = datetime.date.fromisoformat(added_str)
        except ValueError:
            continue
        if added_date >= cutoff:
            cleaned[sym] = data
    return cleaned


def add_to_watchlist(
    watchlist : dict,
    symbol    : str,
    close     : float,
    sma44     : float,
) -> None:
    """
    Add a symbol to the watchlist.
    If the symbol is already present, it is NOT overwritten — the original
    added date is preserved so TTL remains accurate.
    """
    if symbol in watchlist:
        return   # already tracked; do not reset TTL

    watchlist[symbol] = {
        "added": str(datetime.datetime.now(_IST).date()),
        "close": round(close, 2),
        "sma44": round(sma44, 2),
    }


def remove_from_watchlist(watchlist: dict, symbol: str) -> None:
    watchlist.pop(symbol, None)


# ── Alert log I/O ─────────────────────────────────────────────────────────────

def load_alert_log() -> dict:
    log = read_record_map(ALERT_LOG_FILE)
    for entry in log.values():
        if "close_price" not in entry and "buy_price" in entry:
            entry["close_price"] = entry.pop("buy_price")
    return log


def save_alert_log(log: dict) -> None:
    atomic_write_json(ALERT_LOG_FILE, log)


def clean_alert_log(log: dict) -> dict:
    """Remove entries from previous trading days."""
    today = str(datetime.datetime.now(_IST).date())
    return {k: v for k, v in log.items() if v.get("date") == today}


def is_already_alerted(symbol: str, log: dict) -> bool:
    return symbol in log


def mark_alerted(
    symbol         : str,
    log            : dict,
    close_price    : float,
    trade_ready_at : str | None = None,
) -> None:
    now_ist = datetime.datetime.now(_IST)
    entry = {
        "date"       : str(now_ist.date()),
        "time"       : now_ist.strftime("%H:%M:%S"),
        "close_price": close_price,
    }
    if trade_ready_at:
        entry["trade_ready_at"] = trade_ready_at
    log[symbol] = entry
