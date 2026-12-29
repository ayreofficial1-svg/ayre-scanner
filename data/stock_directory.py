"""Local NSE lookup for admin writes and for reading older app content.

stock_companies.csv is the offline fallback, from the December 2026 NSE
ind_nifty500list.csv joined by symbol and ISIN to EQUITY_L.csv, plus the
24 other listed equities covered by the app's logo set. The optional
alternate name is the index spelling. Optional short names keep long or
similar issuers identifiable on small screens. They are display labels
only and never participate in symbol resolution. Former symbols are entries
from symbolchange.csv. Repeated aliases deliberately require a choice.
On refresh keep those conflicts, and check for reused symbols and demergers.
"""
from __future__ import annotations

import csv
import re
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

from config.settings import FYERS_MASTER_FILE
from data.symbols import NIFTY500_CACHE_FILE, load_cached_nifty500

_COMPANIES = Path(__file__).with_name("stock_companies.csv")
_TICKER = re.compile(r"(?:NSE:)?([A-Z0-9&_-]+?)(?:-(?:EQ|BE|BZ|RR))?")


class SymbolError(ValueError):
    """A form entry needs to be corrected or explicitly disambiguated."""


def _name_key(name: str) -> str:
    name = re.sub(r"\b(?:LIMITED|LTD)\.?$", "", name.strip().upper())
    return re.sub(r"[\s.'()\-]+", "", name.replace("&", "AND"))


def _equities(path: Path) -> dict[str, tuple[str, str]]:
    """The scanner already caches NSE_CM. Never make a quote or network call here."""
    stocks = {}
    try:
        with path.open(encoding="utf-8-sig", newline="") as source:
            for row in csv.reader(source):
                if len(row) < 10 or not re.fullmatch(r"INE[A-Z0-9]{8}\d", row[5]):
                    continue
                ticker = row[9].strip()
                if ticker.startswith("NSE:") and ticker.endswith(("-EQ", "-BE", "-BZ", "-RR")):
                    stocks[ticker[4:].rsplit("-", 1)[0]] = (row[1].strip(), row[5])
    except (OSError, UnicodeError, csv.Error):
        return {}
    return stocks


class StockDirectory:
    def __init__(self, members: dict[str, str | None], equities: dict[str, tuple[str, str]]):
        with _COMPANIES.open(encoding="utf-8", newline="") as source:
            seed = {row["symbol"]: row for row in csv.DictReader(source)}
        if not members:
            members = {s: r["isin"] for s, r in seed.items() if r["nifty500"] == "1"}

        # Keep verified non-index tickers available, including former members.
        # Only suggest additional companies with a known name and matching ISIN.
        extras = {s: r["isin"] for s, r in seed.items() if s not in members and
                  (equities.get(s, (None, None))[1] == r["isin"] or
                   (not equities and r["nifty500"] == "0"))}
        self.symbols = members.keys() | extras.keys() | equities.keys()
        self.stocks = []
        self._labels = {s: name for s, (name, _) in equities.items() if s not in members}
        self._names = defaultdict(set)
        # Retain conflicts even after one of the companies leaves the index.
        history = defaultdict(set)
        for symbol, record in seed.items():
            if record["former_symbol"]:
                history[record["former_symbol"]].add(symbol)
        self._former = {key: ids for key, ids in history.items() if len(ids) > 1}

        for symbol in [*sorted(members), *sorted(extras)]:
            broker_name, broker_isin = equities.get(symbol, ("", ""))
            isin = members.get(symbol) or extras.get(symbol) or broker_isin
            row = seed.get(symbol, {})
            if row and isin and row["isin"] != isin:
                # A split can change the ISIN (e.g. BOSCHLTD). Only keep aliases
                # if the master independently agrees on ticker, ISIN and name.
                if broker_isin != isin or _name_key(broker_name) != _name_key(row["name"]):
                    row = {}
            name = row.get("name") or (broker_name if broker_isin == isin else "")
            self._labels[symbol] = row.get("short_name") or name
            alternate = row.get("alternate_name")
            former = row.get("former_symbol")
            aliases = [a for a in (alternate, former) if a]
            self.stocks.append({
                "symbol": symbol, "name": name, "aliases": aliases,
                "nifty500": symbol in members,
            })
            for label in (name, alternate):
                if label:
                    self._names[_name_key(label)].add(symbol)
            if former:
                self._former[former] = history[former]

    def resolve(self, value: object) -> str:
        if not isinstance(value, str) or not value.strip():
            raise SymbolError("Enter a stock symbol or company name.")
        text = value.strip().upper()
        if text in self.symbols:
            return text
        match = _TICKER.fullmatch(text)
        ticker = match.group(1) if match else text
        if ticker in self.symbols:
            return ticker
        choices = self._former.get("".join(ticker.split())) or self._names.get(_name_key(text))
        if not choices:
            raise SymbolError("Unknown stock. Select a suggestion or enter a valid NSE ticker.")
        if len(choices) > 1:
            raise SymbolError("Ambiguous stock. Choose one of " + ", ".join(sorted(choices)) + ".")
        return next(iter(choices))

    def for_display(self, row: dict) -> dict:
        """Leave unresolved historical records intact. Never mutate stored objects."""
        try:
            symbol = self.resolve(row.get("symbol"))
        except SymbolError:
            return dict(row)

        # Both public feeds already accept "name". Fill missing or ticker-only
        # labels here, keeping the admin record and any custom title intact.
        result = {**row, "symbol": symbol}
        label = self._labels.get(symbol)
        supplied = str(row.get("name") or "").strip().upper()
        if label and supplied in ("", symbol, str(row.get("symbol")).strip().upper()):
            result["name"] = label
        return result


def _stamp(path: Path) -> int | None:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


def stock_directory(symbols: tuple[str, ...] = ()) -> StockDirectory:
    """Invalidate on scanner refresh or replacement of either local data file."""
    master = Path(FYERS_MASTER_FILE)
    return _cached(symbols, master, _stamp(master), _stamp(Path(NIFTY500_CACHE_FILE)))


@lru_cache(maxsize=1)
def _cached(symbols: tuple[str, ...], master: Path, master_version, index_version) -> StockDirectory:
    members, _ = load_cached_nifty500()
    if symbols:
        # Only the complete scanner universe is supplied here. A partial scan
        # must never shrink the picker or invalidate existing stocks.
        active = [s.removeprefix("NSE:").removesuffix("-EQ") for s in symbols]
        members = {s: members.get(s) for s in active}
    return StockDirectory(members, _equities(master))
